# tests/test_vectorstore.py
"""Creazione della tabella vettoriale: solo l'ingestione può farla (nessun database richiesto)."""

import pytest

from bussola import vectorstore
from bussola.config import Settings


def test_api_senza_tabella_si_ferma_con_un_messaggio_chiaro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vectorstore, "_table_exists", lambda settings: False)

    def nessun_engine(*args: object, **kwargs: object) -> None:
        raise AssertionError("senza tabella l'API non deve nemmeno creare l'engine")

    monkeypatch.setattr(vectorstore.PGEngine, "from_connection_string", nessun_engine)
    with pytest.raises(RuntimeError, match="esegui prima l'ingestione"):
        vectorstore.get_store(Settings(_env_file=None))  # type: ignore[call-arg]
