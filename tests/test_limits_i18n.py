import io
import wave

import pytest
from fastapi.testclient import TestClient

from revoice import server
from revoice.audio.chunking import split_for_streaming
from revoice.audio.normalize import grosze_to_words
from revoice.bank.demo import DEMO_CUSTOMER_ID, create_demo_bank, snapshot
from revoice.bank.model import LimitType
from revoice.clients import llm, tts as tts_client
from revoice.dialog.demo_dialog import DemoDialog
from revoice.dialog.i18n import MSG
from revoice.dialog.lang import detect_lang
from revoice.dialog.nlu import Nlu

DEBIT = "debit-4321"


class R:
    model = "fake"


def make(monkeypatch):
    bank = create_demo_bank()
    d = DemoDialog(bank, DEMO_CUSTOMER_ID)
    state = {}

    def say(text, intent="unknown", slots=None, topic=None):
        monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu(intent, topic, slots or {}), R()))
        return d.respond(text)

    return bank, d, say


# ---- bank ------------------------------------------------------------------------------

def test_default_limits_and_range():
    bank = create_demo_bank()
    assert bank.get_card_limits(DEBIT)[LimitType.ATM] == 100_000
    bank.set_card_limit(DEBIT, LimitType.ATM, 200_000)
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 200_000
    with pytest.raises(ValueError):
        bank.set_card_limit(DEBIT, LimitType.ATM, 5_000_000)  # powyżej zakresu
    with pytest.raises(ValueError):
        bank.set_card_limit(DEBIT, LimitType.ATM, -1)


def test_card_payment_respects_limit_and_status():
    bank = create_demo_bank()
    with pytest.raises(ValueError):
        bank.card_payment(DEBIT, 600_000, "za dużo")
    bank.card_payment(DEBIT, 10_000, "kawa")
    assert bank.get_card_transactions(DEBIT)[-1].description == "kawa"
    bank.block_card(DEBIT)
    with pytest.raises(ValueError):
        bank.card_payment(DEBIT, 100, "x")


def test_unpaid_bills_are_filtered_by_customer():
    bank = create_demo_bank()
    assert len(bank.get_unpaid_bills(DEMO_CUSTOMER_ID)) == 3


def test_snapshot_has_limits_and_card_transactions():
    card = snapshot(create_demo_bank())["accounts"][0]["cards"][0]
    assert {x["type"] for x in card["limits"]} == {"ATM", "CARD", "ONLINE"}
    assert card["limits"][0]["amount"] == "1 000,00 zł"
    assert card["transactions"][0]["description"] == "Wypłata z bankomatu"
    assert card["transactions"][0]["amount_grosze"] < 0


# ---- limity w dialogu --------------------------------------------------------------------

def test_get_limit_asks_for_card_then_lists_all(monkeypatch):
    _, d, say = make(monkeypatch)
    assert "Której karty" in say("jaki mam limit", "get_limit").reply
    r = say("debetowa", "get_limit").reply
    assert "bankomatu" in r and "internetowych" in r and ("1000" in r or "tysiąc" in r)


def test_get_limit_single_type(monkeypatch):
    _, _, say = make(monkeypatch)
    r = say("limit w bankomacie na karcie 4321", "get_limit", {"limit_type": "ATM"}).reply
    assert "bankomatu" in r and ("1000" in r or "tysiąc" in r)


def test_set_limit_collects_missing_parts_and_confirms(monkeypatch):
    bank, d, say = make(monkeypatch)
    assert "Której karty" in say("zmień limit", "set_limit").reply
    assert "Którego limitu" in say("debetowa", "set_limit").reply
    assert "Jaki ma być nowy" in say("bankomat", "set_limit").reply
    r = say("2000", "set_limit").reply
    assert ("2000" in r or "dwa tysiące złotych" in r) and "PIN" in r
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 100_000  # przed "tak" bez zmian
    assert "Nowy dzienny limit" in d.submit_pin("1234").reply
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 200_000


def test_set_limit_out_of_range_is_refused(monkeypatch):
    bank, _, say = make(monkeypatch)
    r = say("ustaw limit", "set_limit", {"card": "4321", "limit_type": "ATM", "new_limit_pln": 50000}).reply
    assert "od" in r and bank.cards[DEBIT].get_limit(LimitType.ATM) == 100_000


def test_set_limit_deny_and_undo(monkeypatch):
    bank, d, say = make(monkeypatch)
    slots = {"card": "4321", "limit_type": "ONLINE", "new_limit_pln": 500}
    say("ustaw", "set_limit", slots)
    assert "Niczego nie zmieniłam" in say("nie").reply
    say("ustaw", "set_limit", slots)
    d.submit_pin("1234")
    assert bank.cards[DEBIT].get_limit(LimitType.ONLINE) == 50_000
    assert "Czy ustawić" in say("cofnij", "cancel_last").reply
    d.submit_pin("1234")
    assert bank.cards[DEBIT].get_limit(LimitType.ONLINE) == 300_000


def test_old_atm_intent_names_still_work(monkeypatch):
    from revoice.dialog.nlu import parse_nlu
    assert parse_nlu({"intent": "get_atm_limit"}).intent == "get_limit"


def test_get_bills_and_card_status(monkeypatch):
    _, _, say = make(monkeypatch)
    r = say("rachunki", "get_bills").reply
    assert "3 nieopłacone rachunki" in r and "Tauron" in r and "15 grudnia" in r
    r = say("status karty", "get_card_status").reply
    assert "aktywna" in r


def test_pay_all_bills(monkeypatch):
    bank, d, say = make(monkeypatch)
    bank.bills["bill-003"].mark_as_paid()  # zostają dwa tańsze, stać nas na oba
    assert "wszystkie rachunki" in say("opłać wszystko", "pay_bill", {"bill": "ALL"}).reply
    assert "PIN" in say("debetowa", "pay_bill").reply
    d.submit_pin("1234")
    assert all(b.is_paid() for b in bank.bills.values())


# ---- język ---------------------------------------------------------------------------------

@pytest.mark.parametrize("text,lang", [
    ("what is my balance", "en"), ("Good morning, I can't use my credit card", "en"),
    ("ile mam na koncie", "pl"), ("zablokuj kartę debetową", "pl"), ("ok", None), ("tak", "pl"),
])
def test_detect_lang(text, lang):
    assert detect_lang(text) == lang


def test_catalog_has_same_keys_in_both_languages():
    assert set(MSG["pl"]) == set(MSG["en"])


def test_english_money_and_answers(monkeypatch):
    amount = grosze_to_words(450_050, "en").lower()
    assert "zlotys" in amount and "groszy" in amount
    _, d, say = make(monkeypatch)
    r = say("what is my balance", "get_balance")
    assert r.lang == "en" and "balance" in r.reply.lower() and "zlotys" in r.reply.lower()
    r = say("block my debit card", "block_card", {"card": "debit"})
    assert "Are you sure you want to block" in r.reply
    assert "has been blocked" in say("yes").reply
    # powrót do polskiego
    r = say("ile mam na koncie", "get_balance")
    assert r.lang == "pl" and "Aktualne saldo" in r.reply


def test_english_faq_and_greeting(monkeypatch):
    _, _, say = make(monkeypatch)
    greeting = say("hello", "greeting").reply.lower()
    assert "hello" in greeting and "ai banking assistant" in greeting
    assert "pay abroad" in say("can I use my card abroad", "faq", topic="abroad").reply


# ---- TTS ------------------------------------------------------------------------------------

def _wav(seconds=0.2, rate=24000):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return b.getvalue()


def test_first_chunk_is_first_sentence_only():
    parts = split_for_streaming("Pierwsze zdanie. Drugie zdanie jest dłuższe. Trzecie.")
    assert parts[0] == "Pierwsze zdanie." and len(parts) == 2


def test_tts_cache_avoids_second_request(monkeypatch):
    calls = []
    tts_client._CACHE.clear()
    monkeypatch.setattr(tts_client, "synthesize",
                        lambda text, **k: calls.append(text) or type("T", (), {"wav": _wav()})())
    for _ in range(3):
        tts_client.synth_chunk("Dzień dobry.", "pl")
    assert calls == ["Dzień dobry."]
    tts_client.synth_chunk("Dzień dobry.", "en")  # inny język = osobny wpis
    assert len(calls) == 2


def test_turn_returns_first_chunk_and_rest_via_job(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu("get_transactions", None, {}), R()))
    monkeypatch.setattr(tts_client, "synth_chunk", lambda c, lang=None, settings=None: _wav())
    c = TestClient(server.app)
    c.post("/api/reset")
    r = c.post("/api/turn-text", json={"text": "ostatnie operacje"}).json()
    assert r["audio_base64"] and r["audio_next"]["count"] >= 2 and r["lang"] == "pl"
    nxt = c.get(f"/api/tts-chunk/{r['audio_next']['job']}/1").json()
    assert nxt["audio_base64"]
    assert c.get("/api/tts-chunk/nope/1").status_code == 404


# ---- PIN: płatności i zmiana limitu wymagają PIN-u, odczyty nie ----

def test_reads_do_not_need_pin(monkeypatch):
    _, d, say = make(monkeypatch)
    for text, intent in (("saldo", "get_balance"), ("rachunki", "get_bills"), ("limity", "get_limit")):
        say(text, intent)
        assert d.ops.pending is None


def test_pay_requires_pin_and_wrong_pin_changes_nothing(monkeypatch):
    bank, d, say = make(monkeypatch)
    slots = {"card": "4321", "limit_type": "ATM", "new_limit_pln": 2000}
    assert "PIN" in say("ustaw", "set_limit", slots).reply
    assert d.ops.pending.needs_pin
    assert "PIN" in say("tak").reply  # "tak" nie zastępuje PIN-u
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 100_000
    r = d.submit_pin("0000")
    assert r.intent == "pin_wrong" and "2" in r.reply and d.ops.pending is not None
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 100_000
    assert d.submit_pin("1234").intent == "pin_ok"
    assert bank.cards[DEBIT].get_limit(LimitType.ATM) == 200_000


def test_three_wrong_pins_cancel_the_operation(monkeypatch):
    bank, d, say = make(monkeypatch)
    say("ustaw", "set_limit", {"card": "4321", "limit_type": "ATM", "new_limit_pln": 2000})
    d.submit_pin("1111"); d.submit_pin("2222")
    assert d.submit_pin("3333").intent == "pin_locked"
    assert d.ops.pending is None and bank.cards[DEBIT].get_limit(LimitType.ATM) == 100_000
    assert d.submit_pin("1234").intent == "pin_none"  # nie ma już czego zatwierdzać


def test_block_card_does_not_need_pin(monkeypatch):
    bank, d, say = make(monkeypatch)
    say("zablokuj", "block_card", {"card": "4321"})
    say("tak")
    assert not bank.cards[DEBIT].is_active()


def test_pin_hashed_in_bank():
    from revoice.bank.demo import DEMO_CUSTOMER_ID, create_demo_bank
    c = create_demo_bank().customers[DEMO_CUSTOMER_ID]
    assert c.pin != "1234" and c.verify_pin("1234") and not c.verify_pin("4321")
