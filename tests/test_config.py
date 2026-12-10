# tests/test_config.py
"""Test della configurazione: chiave dell'API obbligatoria e soglia "vuota = spenta"."""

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
