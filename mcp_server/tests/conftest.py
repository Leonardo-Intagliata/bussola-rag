# mcp_server/tests/conftest.py
"""Configurazione comune dei test: pytest carica questo file prima dei moduli di test."""

import os

import pytest

# server.py richiede RAG_API_KEY già all'import. Nei test si usa una chiave finta: le variabili
# d'ambiente hanno la precedenza sul file .env, quindi i test non leggono mai la chiave vera.
os.environ["RAG_API_KEY"] = "chiave-di-test"
# Modalità dell'identità fissa per i test, qualunque sia AUTH_MODE nel .env della macchina
os.environ["AUTH_MODE"] = "headers"


@pytest.fixture(autouse=True)
def senza_ca_di_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Con il profilo staging il .env indica la CA di Caddy: i test non devono dipenderne."""
    import server  # dopo aver impostato le variabili d'ambiente qui sopra

    monkeypatch.setattr(server.settings, "bussola_api_ca_file", None)
