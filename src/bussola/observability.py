# src/bussola/observability.py
"""Osservabilità leggera di rag-api: log JSON, id di richiesta, contatori per endpoint.

Niente stack di monitoraggio (Prometheus, Grafana...): sul PC di sviluppo bastano
- una riga di log JSON per richiesta (metodo, percorso, stato, durata, request_id), leggibile
  con `docker compose logs rag-api` e filtrabile con jq o grep. I GET /health riusciti del
  controllo di salute di Docker (uno ogni 10 s) vengono solo contati, non scritti;
- l'header X-Request-ID su ogni risposta: lo stesso id compare in tutti i log della richiesta;
- GET /metrics: conteggi per endpoint e stato (compresi 401, 413, 429, 503, che non arrivano
  mai a query_log) e latenza p50/p95 delle ultime richieste.
Mai dati personali nei log: né il testo delle domande né l'id dell'utente.
In Fase 6 gli stessi campi vanno su Azure Monitor / CloudWatch senza cambiare il codice.
"""

import json
import logging
import math
import re
import time
import uuid
from collections import Counter, deque
from collections.abc import Awaitable, Callable, MutableMapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# id della richiesta in corso: lo aggiunge il formatter a ogni riga di log, anche a quelle
# scritte dagli endpoint sincroni (FastAPI copia il contesto nel thread che li esegue)
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# id ricevuti dal client accettati solo se "puliti": niente a capo o caratteri che falsino i log
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Percorsi e metodi conteggiati uno per uno; tutto il resto finisce in "altro"/"ALTRO". Così chi
# chiama URL o metodi HTTP inventati non crea infinite voci in memoria (né nei log).
KNOWN_PATHS = {"/health", "/search", "/ask", "/feedback", "/documents", "/metrics"}
KNOWN_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

# Contati in /metrics ma non scritti nel log quando riescono: solo rumore
QUIET_ENDPOINTS = {"GET /health"}
# Rifiuti previsti (chiave sbagliata, corpo enorme, troppe richieste, occupato): da tenere
# d'occhio, ma non sono errori del servizio. Il nostro 503 è il "riprova tra poco" voluto.
WARNING_STATUSES = {401, 413, 429, 503}

log = logging.getLogger("bussola.http")


# --- log JSON ------------------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    """Una riga JSON per evento. I campi in `extra={"campi": {...}}` diventano chiavi."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "livello": record.levelname,
            "logger": record.name,
            "messaggio": record.getMessage(),
        }
        if request_id := request_id_var.get():
            entry["request_id"] = request_id
        campi = getattr(record, "campi", None)
        if isinstance(campi, dict):
            entry.update(campi)
        if record.exc_info:
            entry["eccezione"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: str, fmt: str) -> None:
    """Log su stderr in formato "json" (container) o "text" (sviluppo dall'host)."""
    handler = logging.StreamHandler()
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # httpx scrive una riga per ogni chiamata a Ollama: la durata è già nella riga "richiesta"
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Il log di accesso di uvicorn è sostituito da RequestLogMiddleware (stessi dati, in JSON
    # e con request_id); i messaggi di avvio di uvicorn passano dal nostro handler.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True


# --- metriche in memoria -------------------------------------------------------------------------
def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)]


class RequestMetrics:
    """Conteggi per endpoint e stato, latenza sulle ultime `window` richieste di ogni endpoint.

    Usata solo dentro il ciclo di eventi (middleware ed endpoint async): niente lock.
    Si azzera al riavvio: per lo storico c'è query_log (infra/postgres/monitoring.sql).
    """

    def __init__(self, window: int = 500) -> None:
        self.started = datetime.now(UTC)
        self._counts: dict[str, Counter[int]] = {}
        self._durations: dict[str, deque[float]] = {}
        self._window = window

    def record(self, endpoint: str, status: int, duration_ms: float) -> None:
        self._counts.setdefault(endpoint, Counter())[status] += 1
        self._durations.setdefault(endpoint, deque(maxlen=self._window)).append(duration_ms)

    def snapshot(self) -> dict[str, Any]:
        endpoints: dict[str, Any] = {}
        for endpoint in sorted(self._counts):
            durations = list(self._durations[endpoint])
            p50, p95 = _percentile(durations, 50), _percentile(durations, 95)
            endpoints[endpoint] = {
                "totale": sum(self._counts[endpoint].values()),
                "per_stato": {str(s): n for s, n in sorted(self._counts[endpoint].items())},
                "latenza_ms": {
                    "p50": round(p50) if p50 is not None else None,
                    "p95": round(p95) if p95 is not None else None,
                    "campioni": len(durations),
                },
            }
        return {"avvio": self.started.isoformat(timespec="seconds"), "endpoint": endpoints}


def endpoint_name(method: str, path: str) -> str:
    method = method if method in KNOWN_METHODS else "ALTRO"
    return f"{method} {path if path in KNOWN_PATHS else 'altro'}"


def log_level_for(status: int) -> int:
    if status in WARNING_STATUSES:
        return logging.WARNING
    return logging.ERROR if status >= 500 else logging.INFO


# --- middleware ----------------------------------------------------------------------------------
class RequestLogMiddleware:
    """Assegna l'id di richiesta, misura la durata, scrive una riga di log e aggiorna le metriche.

    Va aggiunto per ULTIMO (è il più esterno): così vede anche le risposte 413 del limite sulla
    dimensione del corpo e le eccezioni non gestite (registrate come 500).
    """

    def __init__(self, app: ASGIApp, metrics: RequestMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope.get("headers", [])).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status = 500  # se l'app solleva un'eccezione prima di rispondere

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message["headers"] = headers
            await send(message)

        error: Exception | None = None
        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            error = exc  # finisce nella riga di log, con il request_id (uvicorn lo scrive senza)
            raise
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            endpoint = endpoint_name(scope["method"], scope["path"])
            self.metrics.record(endpoint, status, duration_ms)
            if not (endpoint in QUIET_ENDPOINTS and status < 400 and error is None):
                metodo, percorso = endpoint.split(" ", 1)
                log.log(
                    log_level_for(status),
                    "richiesta",
                    exc_info=error,
                    extra={
                        "campi": {
                            "metodo": metodo,
                            "percorso": percorso,
                            "stato": status,
                            "durata_ms": round(duration_ms, 1),
                        }
                    },
                )
            request_id_var.reset(token)
