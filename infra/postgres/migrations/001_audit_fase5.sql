-- infra/postgres/migrations/001_audit_fase5.sql
-- Fase 5.4 (audit). Da applicare UNA volta a un database già esistente: gli script in
-- infra/postgres/init/ girano solo quando il volume viene creato. Idempotente.
--   docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/migrations/001_audit_fase5.sql

BEGIN;

-- /search ora viene registrato come /ask: serve sapere da quale endpoint arriva la riga
ALTER TABLE query_log ADD COLUMN IF NOT EXISTS endpoint TEXT NOT NULL DEFAULT 'ask';

-- feedback ammette solo 1, -1 o NULL (stesso vincolo di 02_schema.sql)
ALTER TABLE query_log DROP CONSTRAINT IF EXISTS query_log_feedback_check;
ALTER TABLE query_log ADD CONSTRAINT query_log_feedback_check CHECK (feedback IN (1, -1));

-- Le righe precedenti hanno user_hash = SHA-256 semplice (16 caratteri), da cui si risale
-- all'utente provando i nomi. Non sono collegabili ai nuovi HMAC: si cancellano.
DELETE FROM query_log WHERE length(user_hash) = 16;

COMMIT;
