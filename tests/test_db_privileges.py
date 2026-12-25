# tests/test_db_privileges.py
"""Minimo privilegio dei ruoli del database (Fase 5.5): cosa ogni servizio può e NON può fare.

Test di integrazione: richiede postgres avviato (porta 5433 sull'host) e i ruoli creati da
infra/postgres/init/05_ruoli.sh. Le password si leggono dal .env.
Si salta SOLO se postgres non risponde: una password sbagliata o un ruolo mancante fanno
FALLIRE il test, perché un controllo di sicurezza che "passa" a configurazione rotta è peggio
di nessun controllo. Ogni prova gira in una transazione annullata: il database non cambia.
"""

import socket
from pathlib import Path

import psycopg
import pytest
from dotenv import dotenv_values
from psycopg import errors

pytestmark = pytest.mark.integration

ENV = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
PASSWORD_VAR = {
    "bussola_api": "API_DB_PASSWORD",
    "bussola_ingest": "INGEST_DB_PASSWORD",
    "bussola_audit": "AUDIT_DB_PASSWORD",
}


HOST, PORT = "127.0.0.1", 5433
DBNAME = ENV.get("POSTGRES_DB") or "bussola"


@pytest.fixture(autouse=True, scope="module")
def postgres_raggiungibile() -> None:
    try:
        socket.create_connection((HOST, PORT), timeout=2).close()
    except OSError:
        pytest.skip(f"postgres non raggiungibile su {HOST}:{PORT} (docker compose up -d postgres)")


def password(var: str) -> str:
    value = ENV.get(var)
    assert value, f"{var} manca nel .env"  # manca la configurazione: errore, non skip
    return value


def connect(role: str) -> psycopg.Connection:
    # nessun try/except: una password sbagliata o un ruolo mancante devono far fallire il test
    return psycopg.connect(
        host=HOST,
        port=PORT,
        dbname=DBNAME,
        user=role,
        password=password(PASSWORD_VAR[role]),
        connect_timeout=3,
    )


# Le operazioni che il codice esegue davvero (api.py, audit.py, ingest.py)
ALLOWED = [
    ("bussola_api", "SELECT count(*) FROM rag_chunks"),
    ("bussola_api", "SELECT count(*) FROM documents"),
    (
        "bussola_api",
        "INSERT INTO query_log (user_hash, endpoint, channel, question) "
        "VALUES ('test', 'ask', 'api', 'prova') RETURNING id",
    ),
    (
        "bussola_api",
        "UPDATE query_log SET feedback = 1 WHERE id = 0 AND user_hash = 'test' "
        "AND endpoint = 'ask' AND created_at > now() - make_interval(days => 7)",
    ),
    ("bussola_ingest", "DELETE FROM rag_chunks WHERE false"),
    ("bussola_ingest", "UPDATE documents SET checksum = checksum WHERE false"),
    (
        "bussola_audit",
        "DELETE FROM query_log WHERE created_at < now() - make_interval(days => 180)",
    ),
    (
        "bussola_audit",
        "UPDATE query_log SET question = '' "
        "WHERE question <> '' AND created_at < now() - make_interval(days => 30)",
    ),
]

# Quello che un bug o una SQL injection NON devono poter fare
FORBIDDEN = [
    ("bussola_api", "SELECT question FROM query_log"),  # domande degli altri utenti
    ("bussola_api", "DELETE FROM query_log"),  # cancellare le proprie tracce
    ("bussola_api", "DELETE FROM rag_chunks"),  # manomettere l'indice
    ("bussola_api", "UPDATE documents SET title = title"),
    ("bussola_api", "CREATE TABLE furto (x int)"),
    ("bussola_ingest", "SELECT count(*) FROM query_log"),
    ("bussola_audit", "SELECT user_hash FROM query_log"),
    ("bussola_audit", "SELECT count(*) FROM rag_chunks"),
]


@pytest.mark.parametrize(("role", "sql"), ALLOWED)
def test_operazione_consentita(role: str, sql: str) -> None:
    with connect(role) as conn:
        conn.execute(sql)
        conn.rollback()


@pytest.mark.parametrize(("role", "sql"), FORBIDDEN)
def test_operazione_vietata(role: str, sql: str) -> None:
    with connect(role) as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(sql)
        conn.rollback()


def test_estensione_vector_aggiornata_alla_versione_dell_immagine() -> None:
    """Dopo un aggiornamento dell'immagine serve ALTER EXTENSION: qui si scopre se è mancato."""
    with connect("bussola_api") as conn:
        riga = conn.execute(
            "SELECT installed_version, default_version FROM pg_available_extensions "
            "WHERE name = 'vector'"
        ).fetchone()
    assert riga is not None
    installata, disponibile = riga
    assert installata == disponibile, "manca la migrazione: vedi infra/postgres/migrations/"


def test_langflow_non_puo_collegarsi_al_database_di_bussola() -> None:
    """Langflow (il servizio più esposto) ha il suo database: in quello di Bussola non entra."""
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        psycopg.connect(
            host=HOST,
            port=PORT,
            dbname=DBNAME,
            user="langflow",
            password=password("LANGFLOW_DB_PASSWORD"),
            connect_timeout=3,
        )
