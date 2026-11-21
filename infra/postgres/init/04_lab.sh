#!/bin/bash
# infra/postgres/init/04_lab.sh
# Database di laboratorio per Langflow (Fase 3).
# I flussi sperimentali scrivono qui le loro collection, con l'utente "langflow":
# non hanno alcun permesso sulle tabelle di Bussola (rag_chunks, documents, query_log).
# Idempotente: si può rieseguire senza errori.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    SELECT 'CREATE DATABASE bussola_lab OWNER langflow'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'bussola_lab')\gexec
EOSQL

# L'estensione vector richiede un superutente: la crea POSTGRES_USER, poi la usa langflow.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname bussola_lab <<-EOSQL
    CREATE EXTENSION IF NOT EXISTS vector;
EOSQL
