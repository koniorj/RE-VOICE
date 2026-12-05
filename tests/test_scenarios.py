"""Scenariusze dialogowe end-to-end (krok 3 planu): do zrobienia.

Każdy scenariusz to skryptowane tury tekstowe z asercjami na stanie banku ORAZ na treści
odpowiedzi. Główna zasada: asystent nie deklaruje operacji, której bank nie wykonał.
"""
import pytest

pytestmark = pytest.mark.skip(reason="czeka na dialog/manager.py")


def test_balance_then_block_then_cancel():
    """Scenariusz z zadania.

    klient:    "Jaki mam stan konta?"        -> odpowiedź z kwotą z banku
    klient:    "Zablokuj mi kartę."          -> prośba o potwierdzenie (stan: karta ACTIVE)
    klient:    "Jednak nie, anuluj."         -> "nic nie zablokowałem" (stan: karta ACTIVE)
    asercje:   bank.get_card().status == ACTIVE, odpowiedź nie zawiera "zablokowałem" jako faktu
    """
