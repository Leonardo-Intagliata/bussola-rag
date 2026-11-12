#!/bin/bash
# infra/postgres/init/03_langflow.sh
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE USER langflow WITH PASSWORD '${LANGFLOW_DB_PASSWORD}';
    CREATE DATABASE langflow OWNER langflow;
EOSQL