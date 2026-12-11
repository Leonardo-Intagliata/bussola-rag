# tests/test_observability.py
"""Test dell'osservabilità di rag-api (src/bussola/observability.py): niente servizi richiesti."""

import asyncio
import json
import logging
from typing import Any

import pytest

from bussola.observability import (
    JsonFormatter,
    RequestLogMiddleware,
    RequestMetrics,
    configure_logging,
    endpoint_name,
    log_level_for,
    request_id_var,
)


# --- log JSON ------------------------------------------------------------------------------------
def _record(msg: str, **extra: Any) -> logging.LogRecord:
    record = logging.LogRecord("bussola.test", logging.INFO, __file__, 1, msg, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_formatter_scrive_json_con_campi_e_request_id() -> None:
    token = request_id_var.set("abc123")
    try:
        line = JsonFormatter().format(_record("richiesta", campi={"stato": 200}))
    finally:
        request_id_var.reset(token)
    entry = json.loads(line)
    assert entry["messaggio"] == "richiesta"
    assert entry["stato"] == 200
    assert entry["request_id"] == "abc123"
    assert entry["livello"] == "INFO"


def test_formatter_senza_richiesta_non_inventa_request_id() -> None:
    entry = json.loads(JsonFormatter().format(_record("avvio")))
    assert "request_id" not in entry


# --- metriche ------------------------------------------------------------------------------------
def test_metriche_contano_per_stato_e_calcolano_i_percentili() -> None:
    metrics = RequestMetrics()
    for ms in range(1, 101):  # 1..100 ms
        metrics.record("POST /search", 200, float(ms))
    metrics.record("POST /search", 429, 1.0)
    snap = metrics.snapshot()["endpoint"]["POST /search"]
    assert snap["totale"] == 101
    assert snap["per_stato"] == {"200": 100, "429": 1}
    assert snap["latenza_ms"]["p95"] == 95


def test_percorsi_e_metodi_sconosciuti_raggruppati() -> None:
    assert endpoint_name("GET", "/health") == "GET /health"
    assert endpoint_name("GET", "/admin/../../etc/passwd") == "GET altro"
    assert endpoint_name("XYZ123", "/ask") == "ALTRO /ask"  # metodi inventati: una voce sola


@pytest.mark.parametrize(
    ("stato", "livello"),
    [
        (200, logging.INFO),
        (404, logging.INFO),
        (401, logging.WARNING),
        (413, logging.WARNING),
        (429, logging.WARNING),
        (503, logging.WARNING),  # il nostro "occupato, riprova": non è un guasto
        (500, logging.ERROR),
    ],
)
def test_livello_di_log_secondo_lo_stato(stato: int, livello: int) -> None:
    assert log_level_for(stato) == livello


def test_configure_logging_zittisce_httpx_e_l_access_log_di_uvicorn() -> None:
    root = logging.getLogger()
    salvati = (root.handlers[:], root.level, logging.getLogger("httpx").level)
    accesso = logging.getLogger("uvicorn.access")
    try:
        configure_logging("INFO", "json")
        assert logging.getLogger("httpx").level == logging.WARNING
        assert accesso.disabled
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        root.handlers, root.level = salvati[0], salvati[1]
        logging.getLogger("httpx").setLevel(salvati[2])
        accesso.disabled = False


# --- middleware ----------------------------------------------------------------------------------
def _call(
    app: Any,
    headers: list[tuple[bytes, bytes]] | None = None,
    method: str = "POST",
    path: str = "/search",
) -> list[dict[str, Any]]:
    metrics = RequestMetrics()
    middleware = RequestLogMiddleware(app, metrics)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        sent.append(dict(message))

    scope = {"type": "http", "method": method, "path": path, "headers": headers or []}
    asyncio.run(middleware(scope, receive, send))
    sent.append({"type": "metriche", "snapshot": metrics.snapshot()})
    return sent


async def _app_ok(scope: Any, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"{}"})


def _request_id(sent: list[dict[str, Any]]) -> str:
    return dict(sent[0]["headers"])[b"x-request-id"].decode()


def test_ogni_risposta_ha_un_request_id_nuovo() -> None:
    sent = _call(_app_ok)
    assert len(_request_id(sent)) == 16
    assert sent[-1]["snapshot"]["endpoint"]["POST /search"]["per_stato"] == {"200": 1}


def test_request_id_del_client_riusato_se_pulito() -> None:
    sent = _call(_app_ok, [(b"x-request-id", b"mcp-42.a_b")])
    assert _request_id(sent) == "mcp-42.a_b"


def test_request_id_con_a_capo_sostituito() -> None:
    """Un id con a capo potrebbe falsare i log: viene ignorato e se ne genera uno nuovo."""
    sent = _call(_app_ok, [(b"x-request-id", b'falso\n{"livello": "INFO"}')])
    assert "\n" not in _request_id(sent) and len(_request_id(sent)) == 16


def test_health_riuscito_contato_ma_non_scritto(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="bussola.http"):
        sent = _call(_app_ok, method="GET", path="/health")
    assert sent[-1]["snapshot"]["endpoint"]["GET /health"]["totale"] == 1
    assert not [r for r in caplog.records if r.name == "bussola.http"]


def test_health_fallito_scritto(caplog: pytest.LogCaptureFixture) -> None:
    async def app_ko(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 503, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    with caplog.at_level(logging.INFO, logger="bussola.http"):
        _call(app_ko, method="GET", path="/health")
    assert [r.campi["stato"] for r in caplog.records] == [503]  # type: ignore[attr-defined]


def test_eccezione_registrata_come_500_e_rilanciata(caplog: pytest.LogCaptureFixture) -> None:
    async def app_rotta(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("guasto")

    metrics = RequestMetrics()
    middleware = RequestLogMiddleware(app_rotta, metrics)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(message: Any) -> None:
        pass

    scope = {"type": "http", "method": "POST", "path": "/ask", "headers": []}
    with caplog.at_level(logging.INFO, logger="bussola.http"), pytest.raises(RuntimeError):
        asyncio.run(middleware(scope, receive, send))
    assert metrics.snapshot()["endpoint"]["POST /ask"]["per_stato"] == {"500": 1}
    assert caplog.records[-1].levelno == logging.ERROR
    assert caplog.records[-1].campi["stato"] == 500  # type: ignore[attr-defined]
    assert caplog.records[-1].exc_info is not None  # traceback nella stessa riga del request_id
    assert request_id_var.get() is None  # il contesto viene ripulito
