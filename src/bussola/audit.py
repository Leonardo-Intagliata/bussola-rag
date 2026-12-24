# src/bussola/audit.py
"""Registro di audit di Bussola (tabella query_log): chi ha chiesto cosa, con quali fonti.

- L'utente è pseudonimizzato con HMAC-SHA256 e un segreto (AUDIT_HMAC_KEY). Con lo SHA-256
  semplice chiunque legga la tabella poteva risalire al nome provando gli id possibili
  ("mario.rossi", "m.rossi"...); senza il segreto non è più possibile. È una pseudonimizzazione,
  non un'anonimizzazione: chi ha il segreto può ancora fare il confronto.
- Non si salva mai il testo delle risposte. Il testo delle domande ha una scadenza (purge).
- Il feedback 👍/👎 si registra solo sulle proprie domande a /ask, entro FEEDBACK_MAX_DAYS.

Pulizia periodica: è un job separato e non un compito dell'API. Gira con il ruolo del database
bussola_audit, l'unico che può cancellare da query_log (infra/postgres/init/05_ruoli.sh).
    docker compose run --rm audit-job
"""

import hashlib
import hmac
import logging

import psycopg

from bussola.config import Settings, get_settings
from bussola.observability import configure_logging

log = logging.getLogger("bussola.audit")

FEEDBACK_MAX_DAYS = 7


def pseudonymize(user_id: str, key: bytes) -> str:
    """HMAC-SHA256 dell'identità, troncato a 32 caratteri esadecimali (128 bit)."""
    return hmac.new(key, user_id.encode(), hashlib.sha256).hexdigest()[:32]


def record(
    conn: psycopg.Connection,
    *,
    user_hash: str,
    endpoint: str,
    channel: str,
    question: str,
    sources: list[str],
    latency_ms: int,
) -> int:
    """Registra una richiesta e restituisce il suo id (serve al feedback)."""
    row = conn.execute(
        "INSERT INTO query_log (user_hash, endpoint, channel, question, source_ids, latency_ms) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (user_hash, endpoint, channel, question, sources, latency_ms),
    ).fetchone()
    if row is None:  # non succede con INSERT ... RETURNING, ma il tipo lo ammette
        raise RuntimeError("INSERT in query_log senza id restituito")
    return int(row[0])


def set_feedback(conn: psycopg.Connection, *, query_id: int, user_hash: str, value: int) -> bool:
    """True se la domanda esiste, è dello stesso utente, è di /ask ed è abbastanza recente.

    Gli id sono numeri progressivi: senza il controllo su user_hash chiunque potrebbe votare le
    domande degli altri provando id a caso.
    """
    cursor = conn.execute(
        "UPDATE query_log SET feedback = %s "
        "WHERE id = %s AND user_hash = %s AND endpoint = 'ask' "
        "AND created_at > now() - make_interval(days => %s)",
        (value, query_id, user_hash, FEEDBACK_MAX_DAYS),
    )
    return cursor.rowcount == 1


def purge(conn: psycopg.Connection, question_days: int, retention_days: int) -> tuple[int, int]:
    """Svuota il testo delle domande vecchie e cancella le righe scadute. Restituisce i conteggi.

    Restano per più tempo solo i dati utili alle metriche (fonti, latenza, feedback), legati a
    un utente pseudonimizzato; il testo della domanda, che può contenere dati personali, dura meno.
    """
    deleted = conn.execute(
        "DELETE FROM query_log WHERE created_at < now() - make_interval(days => %s)",
        (retention_days,),
    ).rowcount
    cleared = conn.execute(
        "UPDATE query_log SET question = '' "
        "WHERE question <> '' AND created_at < now() - make_interval(days => %s)",
        (question_days,),
    ).rowcount
    return cleared, deleted


def main() -> None:
    settings: Settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)  # JSON nel container (LOG_FORMAT)
    with psycopg.connect(settings.psycopg_dsn) as conn:
        cleared, deleted = purge(conn, settings.audit_question_days, settings.audit_retention_days)
        conn.commit()
    log.info(
        "Pulizia di query_log: %d domande svuotate (oltre %d giorni), %d righe cancellate "
        "(oltre %d giorni)",
        cleared,
        settings.audit_question_days,
        deleted,
        settings.audit_retention_days,
    )


if __name__ == "__main__":
    main()
