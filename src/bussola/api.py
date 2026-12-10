# src/bussola/api.py
"""API REST di Bussola: /health, /search, /ask, /documents."""

import hashlib
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from langchain_core.documents import Document
from pydantic import BaseModel, Field

from bussola.config import CLEARANCE_LEVELS, get_settings
from bussola.providers import get_chat_model
from bussola.rag import UserContext, answer, cited_ids, retrieve
from bussola.vectorstore import get_store

settings = get_settings()
logging.basicConfig(
    level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
log = logging.getLogger("bussola.api")
# Fail fast: senza una chiave robusta l'API non parte (prima partiva con "dev-only").
API_KEY = settings.api_key().encode()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.store = get_store(settings)
    app.state.llm = get_chat_model(settings)
    log.info(
        "Bussola API pronta (llm=%s/%s, embedding=%s)",
        settings.llm_provider,
        settings.llm_model,
        settings.embedding_model,
    )
    yield


app = FastAPI(title="Bussola API", version="0.1.0", lifespan=lifespan)


# --- sicurezza -------------------------------------------------------------
def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    # header mancante o errato -> 401 (non 422): è un problema di autenticazione.
    # Confronto tra bytes: con una str non ASCII compare_digest solleverebbe TypeError (500).
    if x_api_key is None or not secrets.compare_digest(x_api_key.encode(), API_KEY):
        raise HTTPException(status_code=401, detail="API key non valida")


def current_user(
    x_user_id: Annotated[str, Header()] = "anonimo",
    x_user_departments: Annotated[str, Header()] = "",
    x_user_clearance: Annotated[str, Header()] = "pubblico",
) -> UserContext:
    """SVILUPPO: identità dagli header. PRODUZIONE: dai claim del token (Entra ID / Cognito)."""
    if x_user_clearance not in CLEARANCE_LEVELS:
        raise HTTPException(status_code=400, detail="Livello di riservatezza non valido")
    departments = tuple(d.strip() for d in x_user_departments.split(",") if d.strip())
    return UserContext(user_id=x_user_id, departments=departments, clearance=x_user_clearance)


Auth = Depends(require_api_key)
User = Annotated[UserContext, Depends(current_user)]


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


def audit(user: UserContext, channel: str, question: str, sources: list[Source], ms: int) -> None:
    user_hash = hashlib.sha256(user.user_id.encode()).hexdigest()[:16]
    try:
        with psycopg.connect(settings.psycopg_dsn) as conn:
            conn.execute(
                "INSERT INTO query_log (user_hash, channel, question, source_ids, latency_ms) "
                "VALUES (%s, %s, %s, %s, %s)",
                (user_hash, channel, question, [s.source for s in sources], ms),
            )
    except psycopg.Error:
        log.exception("Audit non registrato")  # l'audit non deve bloccare la risposta


# --- endpoint --------------------------------------------------------------
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/search", dependencies=[Auth])
def search(req: AskRequest, user: User, request: Request) -> list[Source]:
    docs = retrieve(
        request.app.state.store,
        req.question,
        user,
        settings.retrieval_k,
        settings.retrieval_max_distance,
    )
    return to_sources(docs, excerpt_chars=None)


@app.post("/ask", dependencies=[Auth])
def ask(req: AskRequest, user: User, request: Request) -> AskResponse:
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
    ms = int((time.perf_counter() - start) * 1000)
    # L'audit registra tutto ciò che il retrieval ha passato all'LLM, non solo le fonti citate.
    audit(user, req.channel, req.question, retrieved, ms)
    return AskResponse(answer=text, sources=sources, latency_ms=ms)


@app.get("/documents", dependencies=[Auth])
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
