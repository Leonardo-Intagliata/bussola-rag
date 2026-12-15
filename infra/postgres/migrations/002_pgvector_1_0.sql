-- infra/postgres/migrations/002_pgvector_1_0.sql
-- pgvector 0.8.7 -> 1.0.0 (PR #7 di Dependabot, dicembre 2026).
-- Da applicare UNA volta a un volume già esistente, DOPO aver avviato postgres con l'immagine
-- pgvector/pgvector:1.0.0-pg17-bookworm. Un volume nuovo nasce già con la 1.0.0 (01_extensions.sql).
-- Va eseguito in OGNI database che ha l'estensione vector (oggi bussola e bussola_lab):
--   docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/migrations/002_pgvector_1_0.sql
--   docker compose exec -T postgres psql -U bussola -d bussola_lab < infra/postgres/migrations/002_pgvector_1_0.sql
-- ATTENZIONE: dopo questo comando l'immagine 0.8.7 non va più usata con il volume. Per tornare
-- indietro serve il backup fatto prima (pg_dump -Fc di entrambi i database).
-- Idempotente: se l'estensione è già alla versione dell'immagine, non fa nulla.
-- Dalla 1.0 le scansioni iterative HNSW sono attive di default. Bussola non cambia le query:
-- ogni ricerca ha ORDER BY ... LIMIT k e la soglia di distanza è applicata in Python
-- (rag.filter_by_distance), non in SQL.

-- interrompe lo script al primo errore (psql restituisce un codice d'uscita diverso da 0)
\set ON_ERROR_STOP on

ALTER EXTENSION vector UPDATE;

SELECT extversion FROM pg_extension WHERE extname = 'vector';
