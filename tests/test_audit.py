# tests/test_audit.py
"""Test del registro di audit (src/bussola/audit.py) con una connessione finta: niente database."""

import hashlib
from dataclasses import dataclass, field
from typing import Any

from bussola.audit import FEEDBACK_MAX_DAYS, pseudonymize, purge, record, set_feedback

KEY = b"segreto-di-test-lungo-almeno-32-caratteri!"


@dataclass
class FakeCursor:
    rowcount: int = 1
    row: tuple[Any, ...] | None = (42,)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


@dataclass
class FakeConn:
    """Registra le query eseguite; ogni execute restituisce il cursore successivo della lista."""

    cursors: list[FakeCursor] = field(default_factory=lambda: [FakeCursor()])
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)

    def execute(self, sql: str, params: tuple[Any, ...]) -> FakeCursor:
        self.calls.append((" ".join(sql.split()), params))
        return self.cursors[len(self.calls) - 1]


# --- pseudonimizzazione --------------------------------------------------------------------------
def test_pseudonimo_stabile_e_lungo_128_bit() -> None:
    assert pseudonymize("mario.rossi", KEY) == pseudonymize("mario.rossi", KEY)
    assert len(pseudonymize("mario.rossi", KEY)) == 32


def test_pseudonimo_dipende_dal_segreto() -> None:
    assert pseudonymize("mario.rossi", KEY) != pseudonymize("mario.rossi", b"x" * 40)


def test_pseudonimo_non_e_lo_sha256_semplice() -> None:
    """Il vecchio hash si ricava provando i nomi; quello nuovo no, senza il segreto."""
    vecchio = hashlib.sha256(b"mario.rossi").hexdigest()
    assert pseudonymize("mario.rossi", KEY) != vecchio[:32]


# --- scrittura -----------------------------------------------------------------------------------
def test_record_salva_endpoint_e_fonti_e_restituisce_l_id() -> None:
    conn = FakeConn()
    query_id = record(
        conn,  # type: ignore[arg-type]
        user_hash="abc",
        endpoint="search",
        channel="mcp",
        question="Come configuro la VPN?",
        sources=["it/pubblico/guida_vpn.md"],
        latency_ms=120,
    )
    sql, params = conn.calls[0]
    assert query_id == 42
    assert "RETURNING id" in sql
    fonti = ["it/pubblico/guida_vpn.md"]
    assert params == ("abc", "search", "mcp", "Come configuro la VPN?", fonti, 120)


def test_feedback_solo_sulle_proprie_domande_di_ask_e_recenti() -> None:
    conn = FakeConn()
    assert set_feedback(conn, query_id=7, user_hash="abc", value=-1)  # type: ignore[arg-type]
    sql, params = conn.calls[0]
    assert "user_hash = %s" in sql and "endpoint = 'ask'" in sql and "make_interval" in sql
    assert params == (-1, 7, "abc", FEEDBACK_MAX_DAYS)


def test_feedback_su_domanda_altrui_o_inesistente_restituisce_false() -> None:
    conn = FakeConn(cursors=[FakeCursor(rowcount=0)])
    assert not set_feedback(conn, query_id=7, user_hash="altro", value=1)  # type: ignore[arg-type]


# --- retention -----------------------------------------------------------------------------------
def test_purge_cancella_le_righe_scadute_e_svuota_le_domande_vecchie() -> None:
    conn = FakeConn(cursors=[FakeCursor(rowcount=3), FakeCursor(rowcount=10)])
    cleared, deleted = purge(conn, question_days=30, retention_days=180)  # type: ignore[arg-type]
    (sql_delete, p_delete), (sql_update, p_update) = conn.calls
    assert sql_delete.startswith("DELETE FROM query_log") and p_delete == (180,)
    assert sql_update.startswith("UPDATE query_log SET question = ''") and p_update == (30,)
    assert (cleared, deleted) == (10, 3)
