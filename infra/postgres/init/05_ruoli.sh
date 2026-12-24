#!/bin/bash
# infra/postgres/init/05_ruoli.sh
# Ruoli del database con il minimo privilegio (Fase 5.5).
#
#   bussola_api     rag-api: legge indice e documenti, scrive il registro di audit ma NON ne legge
#                   il testo delle domande; aggiorna solo la colonna feedback
#   bussola_ingest  ingest: scrive l'indice (rag_chunks) e il registro dei documenti
#   bussola_audit   job di conservazione: svuota le domande vecchie e cancella le righe scadute
#
# Nessun altro utente (es. "langflow", il servizio più esposto) può collegarsi a questo
# database: a PUBLIC vengono tolti i permessi che Postgres concede di default.
#
# POSTGRES_USER resta l'amministratore (schema, migrazioni, indici) e non lo usa nessun servizio.
# Le password arrivano dalle variabili d'ambiente del container postgres e passano a psql come
# variabili (:'api_password'): niente password nei file versionati né problemi di apici.
#
# Gira da solo alla creazione del volume. Su un volume esistente è idempotente, si rilancia con
# (in Git Bash su Windows serve il prefisso, altrimenti il percorso diventa C:/Program Files/...):
#   MSYS_NO_PATHCONV=1 docker compose exec -T postgres bash /docker-entrypoint-initdb.d/05_ruoli.sh
set -euo pipefail

# Fase 6.3 (profilo staging): le password possono arrivare da file (Docker secrets), con la
# stessa convenzione dell'immagine di Postgres: <VARIABILE>_FILE=/run/secrets/<nome>.
for var in API_DB_PASSWORD INGEST_DB_PASSWORD AUDIT_DB_PASSWORD; do
    file_var="${var}_FILE"
    if [ -n "${!file_var:-}" ]; then
        if [ -n "${!var:-}" ]; then
            echo "$var e $file_var insieme: usane uno solo" >&2
            exit 1
        fi
        export "$var=$(< "${!file_var}")"
    fi
done

: "${API_DB_PASSWORD:?API_DB_PASSWORD mancante}"
: "${INGEST_DB_PASSWORD:?INGEST_DB_PASSWORD mancante}"
: "${AUDIT_DB_PASSWORD:?AUDIT_DB_PASSWORD mancante}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v api_password="$API_DB_PASSWORD" \
    -v ingest_password="$INGEST_DB_PASSWORD" \
    -v audit_password="$AUDIT_DB_PASSWORD" <<'EOSQL'
-- 1. Ruoli (creati solo se mancano) e password (reimpostate ogni volta: così si ruotano)
SELECT format('CREATE ROLE %I LOGIN', r)
FROM unnest(ARRAY['bussola_api', 'bussola_ingest', 'bussola_audit']) AS r
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r)\gexec
ALTER ROLE bussola_api PASSWORD :'api_password';
ALTER ROLE bussola_ingest PASSWORD :'ingest_password';
ALTER ROLE bussola_audit PASSWORD :'audit_password';

-- 2. Accesso al database e allo schema
SELECT format('GRANT CONNECT ON DATABASE %I TO bussola_api, bussola_ingest, bussola_audit',
              current_database())\gexec
-- di default PUBLIC (cioè ogni utente del server) può collegarsi e usare lo schema public
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database())\gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO bussola_api, bussola_ingest, bussola_audit;

-- 3. Ingestione: al primo avvio PGVectorStore crea rag_chunks, poi la riempie e la aggiorna
GRANT CREATE ON SCHEMA public TO bussola_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON documents TO bussola_ingest;
-- le tabelle che ingest creerà (rag_chunks su un volume nuovo) saranno leggibili dall'API
ALTER DEFAULT PRIVILEGES FOR ROLE bussola_ingest IN SCHEMA public
    GRANT SELECT ON TABLES TO bussola_api;
-- su un volume esistente rag_chunks c'è già (creata dall'amministratore): permessi espliciti
DO $$
BEGIN
    IF to_regclass('public.rag_chunks') IS NOT NULL THEN
        GRANT SELECT ON rag_chunks TO bussola_api;
        GRANT SELECT, INSERT, UPDATE, DELETE ON rag_chunks TO bussola_ingest;
    END IF;
END
$$;

-- 4. API: lettura di indice e documenti, registro di audit in sola scrittura
GRANT SELECT ON documents TO bussola_api;
GRANT INSERT ON query_log TO bussola_api;
GRANT USAGE ON SEQUENCE query_log_id_seq TO bussola_api;
-- RETURNING id e il WHERE del feedback leggono solo queste colonne: il testo delle domande no
GRANT SELECT (id, user_hash, endpoint, created_at) ON query_log TO bussola_api;
GRANT UPDATE (feedback) ON query_log TO bussola_api;

-- 5. Job di conservazione: unico ruolo che può cancellare dal registro
GRANT SELECT (created_at, question) ON query_log TO bussola_audit;
GRANT UPDATE (question) ON query_log TO bussola_audit;
GRANT DELETE ON query_log TO bussola_audit;
EOSQL

echo "Ruoli bussola_api, bussola_ingest e bussola_audit configurati"
