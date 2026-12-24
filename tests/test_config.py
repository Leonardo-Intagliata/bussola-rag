# tests/test_config.py
"""Test della configurazione: segreti obbligatori, soglia "vuota = spenta", retention coerente,
modalità dell'identità (fase 6.1), segreti da file e profilo staging (fasi 6.3 e 6.4)."""

import os
from pathlib import Path

import pytest

from bussola.config import Settings


@pytest.fixture(autouse=True)
def senza_variabili_della_macchina(monkeypatch: pytest.MonkeyPatch) -> None:
    """Il README fa eseguire "set -a; source .env": le variabili esportate non devono contare."""
    for name in list(os.environ):
        if name.lower() in Settings.model_fields:
            monkeypatch.delenv(name)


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


# --- segreti da file e profilo staging (fase 6.3, 6.4) -------------------------------------------
def _file(tmp_path: Path, nome: str, contenuto: str) -> Path:
    percorso = tmp_path / nome
    percorso.write_text(contenuto, encoding="utf-8")
    return percorso


def test_segreti_letti_da_file(tmp_path: Path) -> None:
    s = settings(
        rag_api_key_file=_file(tmp_path, "rag_api_key", API_KEY + "\n"),
        audit_hmac_key_file=_file(tmp_path, "audit_hmac_key", AUDIT_KEY + "\n"),
    )
    assert s.api_key() == API_KEY  # l'a capo finale (tipico di "echo >") viene tolto
    assert s.audit_key() == AUDIT_KEY.encode()
    assert API_KEY not in repr(s) and AUDIT_KEY not in repr(s)


def test_valore_e_file_insieme_bloccano_l_avvio(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="RAG_API_KEY e RAG_API_KEY_FILE insieme"):
        settings(rag_api_key=API_KEY, rag_api_key_file=_file(tmp_path, "k", API_KEY))


def test_file_mancante_errore_senza_il_valore(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non leggibile"):
        settings(audit_hmac_key_file=tmp_path / "manca")


def test_file_vuoto_rifiutato(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="vuoto"):
        settings(rag_api_key_file=_file(tmp_path, "k", "  \n"))


def test_password_del_database_inserita_nell_url(tmp_path: Path) -> None:
    s = settings(
        database_url="postgresql+psycopg://bussola_api@postgres:5432/bussola",
        database_password_file=_file(tmp_path, "api_db_password", "p@ss:w/rd#1\n"),
    )
    # caratteri speciali codificati: l'URL resta valido qualunque sia la password
    assert (
        s.database_url
        == "postgresql+psycopg://bussola_api:p%40ss%3Aw%2Frd%231@postgres:5432/bussola"
    )
    assert s.psycopg_dsn.startswith("postgresql://bussola_api:p%40ss")


def test_password_doppia_rifiutata() -> None:
    with pytest.raises(ValueError, match="contiene già una password"):
        settings(
            database_url="postgresql+psycopg://bussola_api:vecchia@postgres:5432/bussola",
            database_password="nuova",
        )


def test_password_del_database_nascosta_nel_repr(tmp_path: Path) -> None:
    s = settings(
        database_url="postgresql+psycopg://bussola_api@postgres:5432/bussola",
        database_password_file=_file(tmp_path, "api_db_password", "PasswordDiProva"),
    )
    assert "PasswordDiProva" in s.database_url
    assert "PasswordDiProva" not in repr(s)


@pytest.mark.parametrize(
    "values",
    [
        {"rag_api_key": API_KEY, "environment": "staging"},
        {"environment": "staging", "rag_api_key": API_KEY},
        {"database_url": "postgresql://postgres:5432/bussola", "database_password": API_KEY},
    ],
)
def test_errori_di_configurazione_senza_segreti(values: dict[str, object]) -> None:
    """Pydantic aggiunge all'errore i valori ricevuti (input_value): finirebbero nei log."""
    with pytest.raises(ValueError) as errore:
        settings(**values)
    testo = str(errore.value)
    assert API_KEY[:6] not in testo and API_KEY[-6:] not in testo


def test_senza_password_separata_url_invariato() -> None:
    url = "postgresql+psycopg://bussola:segreta@localhost:5433/bussola"
    assert settings(database_url=url).database_url == url


def test_staging_richiede_il_token() -> None:
    with pytest.raises(ValueError, match="AUTH_MODE=jwt"):
        settings(environment="staging", auth_mode="headers")
    assert settings(environment="staging", auth_mode="jwt").environment == "staging"


def test_verifica_tls_predefinita_e_ca_mancante(tmp_path: Path) -> None:
    assert settings().api_tls_verify() is True
    with pytest.raises(FileNotFoundError):
        settings(bussola_api_ca_file=tmp_path / "manca.crt").api_tls_verify()
