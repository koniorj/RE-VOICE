"""Wspólna obsługa HTTP: ponawianie przy przeciążeniu współdzielonego API."""
from __future__ import annotations

import random
import time

import requests


class ApiError(RuntimeError):
    """Błąd wywołania zewnętrznego API (status HTTP w `status`, jeśli był)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# 429 i 503 to przeciążenie/kolejka: według dokumentacji warto odczekać i ponowić 1-2 razy.
RETRY_STATUSES = frozenset({429, 503})


def post_with_retry(
    url: str,
    *,
    timeout: float,
    retries: int = 2,
    retry_statuses: frozenset[int] = RETRY_STATUSES,
    **kwargs,
) -> requests.Response:
    """POST z losowym opóźnieniem między próbami. Przekazuj bajty, nie otwarte pliki
    (żądanie może być wysłane ponownie)."""
    last: ApiError | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            raise ApiError(f"{url}: {exc}") from exc
        if resp.ok:
            return resp
        last = ApiError(f"HTTP {resp.status_code} z {url}: {resp.text[:200]}", resp.status_code)
        if resp.status_code not in retry_statuses or attempt == retries:
            break
        time.sleep(random.uniform(1.0, 3.0))
    assert last is not None
    raise last
