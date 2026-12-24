# src/bussola/api.py
"""API REST di Bussola: /health, /search, /ask, /feedback, /documents, /metrics."""

import logging
import math
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from langchain_core.documents import Document
from pydantic import BaseModel, Field

from bussola import audit
from bussola.auth import (
    ANONYMOUS,
    AuthError,
    BadIdentityHeaders,
    TokenVerifier,
    load_public_key,
    resolve_identity,
)
from bussola.config import CLEARANCE_LEVELS, get_settings
from bussola.observability import RequestLogMiddleware, RequestMetrics, configure_logging
from bussola.providers import get_chat_model
from bussola.rag import UserContext, answer, cited_ids, retrieve
from bussola.ratelimit import BodySizeLimitMiddleware, ConcurrencyLimit, SlidingWindowLimiter
from bussola.vectorstore import get_store

settings = get_settings()
configure_logging(settings.log_level, settings.log_format)
log = logging.getLogger("bussola.api")
# Fail fast: senza una chiave robusta l'API non parte (prima partiva con "dev-only").
API_KEY = settings.api_key().encode()
# Stesso principio per il segreto che pseudonimizza gli utenti nel registro di audit.
AUDIT_KEY = settings.audit_key()
# Fase 6.1: con AUTH_MODE=jwt la chiave pubblica si carica all'avvio. Se manca, non è RSA o è
# troppo corta, l'API non parte (fail fast) invece di rifiutare ogni richiesta con un 401.
TOKEN_VERIFIER = (
    TokenVerifier(
        public_key=load_public_key(settings.jwt_public_key_file),
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        max_ttl_s=settings.jwt_max_ttl_minutes * 60,
    )
    if settings.auth_mode == "jwt"
    else None
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.store = get_store(settings)
    app.state.llm = get_chat_model(settings)
    log.info(
        "Bussola API pronta (ambiente=%s, llm=%s/%s, embedding=%s, identità=%s)",
        settings.environment,
        settings.llm_provider,
        settings.llm_model,
        settings.embedding_model,
        settings.auth_mode,
    )
    yield


# Fase 6.4: in staging niente /docs, /redoc e /openapi.json. La documentazione interattiva
# descrive ogni endpoint e parametro: utile in sviluppo, superflua per chi attacca il servizio.
DOCS = settings.environment == "development"
# Versione letta da pyproject.toml (pacchetto installato): una sola fonte da tenere allineata
app = FastAPI(
    title="Bussola API",
    version=version("bussola"),
    lifespan=lifespan,
    docs_url="/docs" if DOCS else None,
    redoc_url="/redoc" if DOCS else None,
    openapi_url="/openapi.json" if DOCS else None,
)
# Primo controllo, prima ancora della chiave: un corpo enorme non arriva nemmeno a FastAPI
app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
# Aggiunto per ultimo = il più esterno: registra anche i 413 qui sopra e gli errori non gestiti
metrics = RequestMetrics()
app.add_middleware(RequestLogMiddleware, metrics=metrics)

ask_limiter = SlidingWindowLimiter(settings.rate_limit_ask_per_minute)
other_limiter = SlidingWindowLimiter(settings.rate_limit_other_per_minute)
ask_slots = ConcurrencyLimit(settings.ask_max_concurrent)


# --- sicurezza -------------------------------------------------------------
def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    # header mancante o errato -> 401 (non 422): è un problema di autenticazione.
    # Confronto tra bytes: con una str non ASCII compare_digest solleverebbe TypeError (500).
    if x_api_key is None or not secrets.compare_digest(x_api_key.encode(), API_KEY):
        raise HTTPException(status_code=401, detail="API key non valida")


def current_user(
    authorization: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str, Header()] = ANONYMOUS,
    x_user_departments: Annotated[str, Header()] = "",
    x_user_clearance: Annotated[str, Header()] = "pubblico",
) -> UserContext:
    """Chi sta chiedendo. AUTH_MODE=jwt: solo dal token firmato, gli header X-User-* sono
    ignorati. AUTH_MODE=headers (SOLO SVILUPPO): dagli header dichiarati dal client."""
    try:
        identity = resolve_identity(
            settings.auth_mode,
            authorization=authorization,
            x_user_id=x_user_id,
            x_user_departments=x_user_departments,
            x_user_clearance=x_user_clearance,
            verifier=TOKEN_VERIFIER,
        )
    except AuthError as exc:
        # Il motivo (es. ExpiredSignatureError) va solo nei log, il token mai.
        # Al client un messaggio generico: non deve sapere quale controllo è fallito.
        log.warning("Token rifiutato: %s", exc)
        raise HTTPException(
            status_code=401,
            detail="Token mancante o non valido",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except BadIdentityHeaders as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return UserContext(
        user_id=identity.user_id, departments=identity.departments, clearance=identity.clearance
    )


Auth = Depends(require_api_key)
User = Annotated[UserContext, Depends(current_user)]


def _enforce(limiter: SlidingWindowLimiter, user: UserContext) -> None:
    wait = limiter.hit(user.user_id)
    if wait is not None:
        raise HTTPException(
            status_code=429,
            detail="Troppe richieste: riprova tra poco",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )


def limit_ask(user: User) -> None:
    _enforce(ask_limiter, user)


def limit_other(user: User) -> None:
    _enforce(other_limiter, user)


# Nelle liste "dependencies" Auth viene prima: una chiave sbagliata riceve 401 senza consumare
# il limite dell'utente indicato negli header o nel token (che non viene nemmeno verificato).
AskLimit = Depends(limit_ask)
OtherLimit = Depends(limit_other)


# --- modelli ---------------------------------------------------------------
class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    channel: str = Field(default="api", pattern="^(api|mcp|langflow)$")


class Source(BaseModel):
    id: int
    title: str
    source: str
    page: int | None
    excerpt: str
    # distanza coseno dalla domanda (0 = identico): serve a calibrare RETRIEVAL_MAX_DISTANCE
    distance: float | None = None


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]
    latency_ms: int
    # id della riga di audit, da usare con /feedback; None se l'audit non è stato registrato
    query_id: int | None = None


class FeedbackRequest(BaseModel):
    query_id: int = Field(gt=0)
    value: Literal[1, -1]  # 1 = risposta utile, -1 = non utile


# Anteprima delle fonti in /ask. /search restituisce il chunk intero (~1.000 caratteri):
# chi lo usa (tool MCP cerca_documenti, agente) deve poter leggere la risposta, non solo l'inizio.
ASK_EXCERPT_CHARS = 300


def to_sources(docs: list[Document], excerpt_chars: int | None = ASK_EXCERPT_CHARS) -> list[Source]:
    return [
        Source(
            id=i,
            title=d.metadata["title"],
            source=d.metadata["source"],
            page=d.metadata.get("page"),
            excerpt=d.page_content[:excerpt_chars],
            distance=d.metadata.get("distance"),
        )
        for i, d in enumerate(docs, start=1)
    ]


def log_query(
    user: UserContext,
    endpoint: str,
    channel: str,
    question: str,
    sources: list[Source],
    ms: int,
) -> int | None:
    """Registra la richiesta in query_log; restituisce l'id, o None se il database non risponde."""
    try:
        with psycopg.connect(settings.psycopg_dsn) as conn:
            return audit.record(
                conn,
                user_hash=audit.pseudonymize(user.user_id, AUDIT_KEY),
                endpoint=endpoint,
                channel=channel,
                question=question,
                sources=[s.source for s in sources],
                latency_ms=ms,
            )
    except psycopg.Error:
        log.exception("Audit non registrato")  # l'audit non deve bloccare la risposta
        return None


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


# --- endpoint --------------------------------------------------------------
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/search", dependencies=[Auth, OtherLimit])
def search(req: AskRequest, user: User, request: Request) -> list[Source]:
    start = time.perf_counter()
    docs = retrieve(
        request.app.state.store,
        req.question,
        user,
        settings.retrieval_k,
        settings.retrieval_max_distance,
    )
    sources = to_sources(docs, excerpt_chars=None)
    # Anche /search va nel registro: restituisce i chunk interi (tool MCP cerca_documenti, agente)
    log_query(user, "search", req.channel, req.question, sources, _ms(start))
    return sources


@app.post("/ask", dependencies=[Auth, AskLimit])
def ask(req: AskRequest, user: User, request: Request) -> AskResponse:
    if not ask_slots.try_acquire():
        raise HTTPException(
            status_code=503,
            detail="Bussola sta già rispondendo ad altre domande: riprova tra poco",
            headers={"Retry-After": "15"},
        )
    try:
        return _ask(req, user, request)
    finally:
        ask_slots.release()


def _ask(req: AskRequest, user: UserContext, request: Request) -> AskResponse:
    start = time.perf_counter()
    docs = retrieve(
        request.app.state.store,
        req.question,
        user,
        settings.retrieval_k,
        settings.retrieval_max_distance,
    )
    text = answer(request.app.state.llm, req.question, docs)
    retrieved = to_sources(docs)
    # All'utente solo le fonti citate nella risposta (gli id restano quelli dei [n] nel testo).
    # Risposta "non ho trovato" = nessuna citazione = nessuna fonte.
    cited = cited_ids(text)
    sources = [s for s in retrieved if s.id in cited]
    ms = _ms(start)
    # L'audit registra tutto ciò che il retrieval ha passato all'LLM, non solo le fonti citate.
    # Il testo della risposta non viene mai salvato.
    query_id = log_query(user, "ask", req.channel, req.question, retrieved, ms)
    return AskResponse(answer=text, sources=sources, latency_ms=ms, query_id=query_id)


@app.post("/feedback", dependencies=[Auth, OtherLimit], status_code=204, response_class=Response)
def feedback(req: FeedbackRequest, user: User) -> Response:
    """👍/👎 su una propria risposta di /ask. Stessa risposta (404) se l'id non esiste o è di
    un altro utente: chi prova id a caso non scopre quali domande esistono."""
    # Senza identità tutti gli anonimi avrebbero lo stesso pseudonimo e potrebbero votare
    # le domande gli uni degli altri.
    if not user.user_id.strip() or user.user_id == ANONYMOUS:
        raise HTTPException(status_code=401, detail="Il feedback richiede l'identità dell'utente")
    with psycopg.connect(settings.psycopg_dsn) as conn:
        found = audit.set_feedback(
            conn,
            query_id=req.query_id,
            user_hash=audit.pseudonymize(user.user_id, AUDIT_KEY),
            value=req.value,
        )
    if not found:
        raise HTTPException(status_code=404, detail="Domanda non trovata")
    return Response(status_code=204)


@app.get("/metrics", dependencies=[Auth, OtherLimit])
async def metrics_endpoint() -> dict[str, Any]:
    """Conteggi per endpoint e stato e latenza p50/p95 dall'avvio (nessun dato personale).

    async: gira nello stesso ciclo di eventi del middleware che aggiorna i contatori,
    quindi non serve un lock.
    """
    return metrics.snapshot()


@app.get("/documents", dependencies=[Auth, OtherLimit])
def documents(user: User) -> list[dict[str, Any]]:
    """Elenco dei documenti VISIBILI all'utente (usato dalla resource MCP in fase 4)."""
    level = CLEARANCE_LEVELS.index(user.clearance)
    allowed_conf = CLEARANCE_LEVELS[: level + 1]
    with psycopg.connect(settings.psycopg_dsn) as conn:
        rows = conn.execute(
            "SELECT title, source_path, department, confidentiality, ingested_at FROM documents "
            "WHERE department = ANY(%s) AND confidentiality = ANY(%s) ORDER BY title",
            ([*user.departments, "tutti"], allowed_conf),
        ).fetchall()
    return [
        {
            "title": r[0],
            "source": r[1],
            "department": r[2],
            "confidentiality": r[3],
            "ingested_at": r[4].isoformat(),
        }
        for r in rows
    ]
