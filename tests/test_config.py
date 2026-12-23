# tests/test_config.py
"""Test della configurazione: segreti obbligatori, soglia "vuota = spenta", retention coerente,
modalità dell'identità (fase 6.1)."""

import pytest

from bussola.config import Settings


def settings(**values: object) -> Settings:
    # _env_file=None: il test non deve leggere il .env vero della macchina
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "key",
    [None, "", "dev-only", "genera_una_chiave_lunga_casuale", "corta-ma-casuale-123"],
)
def test_chiave_mancante_o_debole_blocca_l_avvio(key: str | None) -> None:
    with pytest.raises(ValueError, match="RAG_API_KEY"):
        settings(rag_api_key=key).api_key()


def test_chiave_robusta_accettata() -> None:
    key = "x" * 8 + "Q7m2-Lp9zR4tV8wB1nC6yH3kJ5sD0fG"  # 40 caratteri
    assert settings(rag_api_key=key).api_key() == key


def test_chiave_nascosta_nel_repr() -> None:
    key = "segreto-" + "a" * 40
    assert key not in repr(settings(rag_api_key=key))


@pytest.mark.parametrize("value", ["", "   "])
def test_soglia_vuota_vuol_dire_spenta(value: str) -> None:
    # è ciò che passa Docker Compose con ${RETRIEVAL_MAX_DISTANCE:-}
    assert settings(retrieval_max_distance=value).retrieval_max_distance is None


def test_soglia_numerica() -> None:
    assert settings(retrieval_max_distance="0.55").retrieval_max_distance == 0.55


# --- audit ---------------------------------------------------------------------------------------
API_KEY = "a" * 8 + "Q7m2-Lp9zR4tV8wB1nC6yH3kJ5sD0fG"
AUDIT_KEY = "b" * 8 + "X1c9-Rt5yU2iO8pA4sD7fG0hJ3kL6zM"


@pytest.mark.parametrize("key", [None, "", "genera_una_chiave_lunga_casuale", "corta-123"])
def test_segreto_audit_mancante_o_debole_blocca_l_avvio(key: str | None) -> None:
    with pytest.raises(ValueError, match="AUDIT_HMAC_KEY"):
        settings(rag_api_key=API_KEY, audit_hmac_key=key).audit_key()


def test_segreto_audit_diverso_dalla_chiave_api() -> None:
    with pytest.raises(ValueError, match="diversa da RAG_API_KEY"):
        settings(rag_api_key=API_KEY, audit_hmac_key=API_KEY).audit_key()


def test_segreto_audit_robusto_accettato_e_nascosto() -> None:
    s = settings(rag_api_key=API_KEY, audit_hmac_key=AUDIT_KEY)
    assert s.audit_key() == AUDIT_KEY.encode()
    assert AUDIT_KEY not in repr(s)


def test_retention_delle_domande_non_supera_quella_delle_righe() -> None:
    with pytest.raises(ValueError, match="AUDIT_QUESTION_DAYS"):
        settings(audit_question_days=200, audit_retention_days=100)


@pytest.mark.parametrize("days", [0, -1])
def test_retention_almeno_un_giorno(days: int) -> None:
    with pytest.raises(ValueError):
        settings(audit_question_days=days)


# --- identità (fase 6.1) -------------------------------------------------------------------------
def test_modalita_identita_predefinita_header() -> None:
    assert settings().auth_mode == "headers"


@pytest.mark.parametrize("mode", ["JWT", "token", ""])
def test_modalita_identita_sconosciuta_blocca_l_avvio(mode: str) -> None:
    with pytest.raises(ValueError):
        settings(auth_mode=mode)


@pytest.mark.parametrize("minutes", [0, 1441])
def test_durata_massima_dei_token_limitata(minutes: int) -> None:
    with pytest.raises(ValueError):
        settings(jwt_max_ttl_minutes=minutes)
