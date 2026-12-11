# src/bussola/ratelimit.py
"""Limiti delle richieste di rag-api: frequenza per utente, risposte in parallelo, dimensione.

Tutto in memoria e senza dipendenze esterne: va bene con UN processo (uvicorn senza --workers),
che è la configurazione di Bussola. Con più processi o più istanze ognuno conterebbe per conto
suo: lì il conteggio va spostato su un archivio condiviso (Redis, per esempio con la libreria
`limits`) o, meglio, sul gateway davanti all'API (Fase 6). Questo resta il secondo livello.
"""

import json
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from starlette.exceptions import HTTPException

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class SlidingWindowLimiter:
    """Al massimo `max_requests` richieste per chiave negli ultimi `window_s` secondi.

    Finestra scorrevole: si ricordano gli istanti delle ultime richieste, non un contatore che
    si azzera al minuto esatto (con il contatore fisso si potrebbero fare 2×N richieste a
    cavallo di due minuti).
    """

    def __init__(
        self,
        max_requests: int,
        window_s: float = 60.0,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_requests = max_requests
        self.window_s = window_s
        self.max_keys = max_keys
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()  # gli endpoint sincroni di FastAPI girano in più thread

    def hit(self, key: str) -> float | None:
        """Registra una richiesta: None se è consentita, altrimenti i secondi da attendere."""
        now = self._clock()
        with self._lock:
            if key not in self._hits and len(self._hits) >= self.max_keys:
                self._sweep(now)
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return self.window_s - (now - hits[0])
            hits.append(now)
            return None

    def _sweep(self, now: float) -> None:
        """Dimentica le chiavi senza richieste recenti: tanti id diversi non riempiono la RAM."""
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window_s]:
            del self._hits[key]


class ConcurrencyLimit:
    """Al massimo `limit` richieste in elaborazione insieme; le altre ricevono subito un no.

    Con l'LLM su CPU (Ollama con una richiesta alla volta) le domande in più finirebbero in
    coda per minuti, occupando thread e connessioni: meglio un 503 immediato con Retry-After.
    """

    def __init__(self, limit: int) -> None:
        self._semaphore = threading.BoundedSemaphore(limit)

    def try_acquire(self) -> bool:
        return self._semaphore.acquire(blocking=False)

    def release(self) -> None:
        self._semaphore.release()


class BodySizeLimitMiddleware:
    """Rifiuta con 413 i corpi più grandi di `max_bytes`, senza leggerli tutti in memoria."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers", [])).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await self._reject(send)  # rifiuto subito, prima di leggere il corpo
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # corpo senza Content-Length (chunked) o più lungo di quanto dichiarato:
                    # FastAPI trasforma l'eccezione nella risposta 413
                    raise HTTPException(status_code=413, detail=self._detail())
            return message

        await self.app(scope, limited_receive, send)

    def _detail(self) -> str:
        return f"Richiesta troppo grande (massimo {self.max_bytes} byte)"

    async def _reject(self, send: Send) -> None:
        body = json.dumps({"detail": self._detail()}, ensure_ascii=False).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
