# mcp_server/tests/conftest.py
"""Configurazione comune dei test: pytest carica questo file prima dei moduli di test."""

import os

# server.py richiede RAG_API_KEY già all'import. Nei test si usa una chiave finta: le variabili
# d'ambiente hanno la precedenza sul file .env, quindi i test non leggono mai la chiave vera.
os.environ["RAG_API_KEY"] = "chiave-di-test"
# Modalità dell'identità fissa per i test, qualunque sia AUTH_MODE nel .env della macchina
os.environ["AUTH_MODE"] = "headers"
