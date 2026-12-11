# tests/test_ratelimit.py
"""Test dei limiti di rag-api (src/bussola/ratelimit.py): orologio finto, nessun servizio."""

import asyncio
from typing import Any

import pytest
from starlette.exceptions import HTTPException

from bussola.ratelimit import BodySizeLimitMiddleware, ConcurrencyLimit, SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# --- frequenza -----------------------------------------------------------------------------------
def test_consente_n_richieste_poi_indica_quanto_attendere() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(3, 60, clock=clock)
    assert [limiter.hit("mario") for _ in range(3)] == [None, None, None]
    clock.now += 20
    assert limiter.hit("mario") == pytest.approx(40)  # la prima richiesta esce tra 40 s


def test_la_finestra_scorre() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(2, 60, clock=clock)
    limiter.hit("mario")
    clock.now += 30
    limiter.hit("mario")
    clock.now += 31  # la prima ha più di 60 s: c'è di nuovo posto
    assert limiter.hit("mario") is None
    assert limiter.hit("mario") is not None


def test_ogni_utente_ha_il_suo_limite() -> None:
    limiter = SlidingWindowLimiter(1, 60, clock=FakeClock())
    assert limiter.hit("mario") is None
    assert limiter.hit("anna") is None
    assert limiter.hit("mario") is not None


def test_richiesta_rifiutata_non_allunga_l_attesa() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 60, clock=clock)
    limiter.hit("mario")
    for _ in range(10):  # chi insiste non peggiora la propria posizione
        limiter.hit("mario")
    clock.now += 60
    assert limiter.hit("mario") is None


def test_tanti_id_diversi_non_riempiono_la_memoria() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(5, 60, max_keys=100, clock=clock)
    for i in range(100):
        limiter.hit(f"utente-{i}")
    clock.now += 61
    limiter.hit("nuovo")  # oltre il tetto: le chiavi scadute vengono dimenticate
    assert len(limiter._hits) == 1


# --- elaborazioni in parallelo -------------------------------------------------------------------
def test_concorrenza_oltre_il_limite_rifiutata_subito() -> None:
    slots = ConcurrencyLimit(1)
    assert slots.try_acquire()
    assert not slots.try_acquire()
    slots.release()
    assert slots.try_acquire()


# --- dimensione del corpo ------------------------------------------------------------------------
def _run(
    middleware: BodySizeLimitMiddleware, headers: list[tuple[bytes, bytes]], chunks: list[bytes]
) -> list[dict[str, Any]]:
    messages = [{"type": "http.request", "body": c, "more_body": True} for c in chunks]
    messages[-1]["more_body"] = False
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0)

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {"type": "http", "headers": headers}
    asyncio.run(middleware(scope, receive, send))
    return sent


async def _app_che_legge_il_corpo(scope: Any, receive: Any, send: Any) -> None:
    while (await receive()).get("more_body"):
        pass
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_corpo_piccolo_passa() -> None:
    mw = BodySizeLimitMiddleware(_app_che_legge_il_corpo, max_bytes=100)
    sent = _run(mw, [(b"content-length", b"10")], [b"x" * 10])
    assert sent[0]["status"] == 200


def test_content_length_eccessivo_rifiutato_senza_chiamare_l_app() -> None:
    async def app_vietata(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError("l'app non doveva essere chiamata")

    mw = BodySizeLimitMiddleware(app_vietata, max_bytes=100)
    sent = _run(mw, [(b"content-length", b"5000")], [b""])
    assert sent[0]["status"] == 413
    assert b"massimo 100 byte" in sent[1]["body"]


def test_corpo_a_pezzi_oltre_il_limite_diventa_413() -> None:
    """Senza Content-Length (chunked) il controllo avviene mentre il corpo viene letto."""
    mw = BodySizeLimitMiddleware(_app_che_legge_il_corpo, max_bytes=100)
    with pytest.raises(HTTPException) as exc:
        _run(mw, [], [b"x" * 60, b"x" * 60])
    assert exc.value.status_code == 413
