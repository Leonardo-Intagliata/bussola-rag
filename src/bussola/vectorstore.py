# src/bussola/vectorstore.py
"""Vector store su PostgreSQL + pgvector (langchain-postgres, PGVectorStore)."""

import logging

import psycopg
from langchain_postgres import Column, PGEngine, PGVectorStore

from bussola.config import Settings
from bussola.providers import get_embeddings

log = logging.getLogger(__name__)

# Colonne "vere" della tabella: sono quelle su cui si filtra (permessi) e si cita (fonte, pagina).
METADATA_COLUMNS = [
    Column("doc_id", "TEXT"),
    Column("source", "TEXT"),
    Column("title", "TEXT"),
    Column("page", "INTEGER"),
    Column("department", "TEXT"),
    Column("confidentiality_level", "INTEGER"),  # 0 pubblico, 1 interno, 2 riservato
]


def _table_exists(settings: Settings) -> bool:
    with psycopg.connect(settings.psycopg_dsn) as conn:
        row = conn.execute("SELECT to_regclass(%s)", (settings.vector_table,)).fetchone()
        return row is not None and row[0] is not None


def get_store(settings: Settings) -> PGVectorStore:
    engine = PGEngine.from_connection_string(url=settings.database_url)
    if not _table_exists(settings):
        log.info("Creo la tabella vettoriale %s", settings.vector_table)
        engine.init_vectorstore_table(
            table_name=settings.vector_table,
            vector_size=settings.embedding_dim,
            metadata_columns=METADATA_COLUMNS,
        )
    return PGVectorStore.create_sync(
        engine=engine,
        table_name=settings.vector_table,
        embedding_service=get_embeddings(settings),
        metadata_columns=[c.name for c in METADATA_COLUMNS],
    )
