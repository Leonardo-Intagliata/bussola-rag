
-- Registro dei documenti sorgente: serve per l'ingestione incrementale
CREATE TABLE IF NOT EXISTS documents (
    doc_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_path    TEXT NOT NULL UNIQUE,          -- es. qualita/interno/PQ-08.pdf
    title          TEXT NOT NULL,
    department     TEXT NOT NULL,
    confidentiality TEXT NOT NULL CHECK (confidentiality IN ('pubblico','interno','riservato')),
    checksum       TEXT NOT NULL,                 -- sha256 del file
    chunk_count    INTEGER NOT NULL DEFAULT 0,
    ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Log di audit: chi ha chiesto cosa e con quali fonti (mai il testo delle risposte).
-- Retention: python -m bussola.audit svuota "question" e cancella le righe scadute.
CREATE TABLE IF NOT EXISTS query_log (
    id            BIGSERIAL PRIMARY KEY,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_hash     TEXT NOT NULL,                  -- HMAC-SHA256 dell'identità (AUDIT_HMAC_KEY)
    endpoint      TEXT NOT NULL DEFAULT 'ask',    -- ask | search
    channel       TEXT NOT NULL,                  -- api | mcp | langflow
    question      TEXT NOT NULL,                  -- svuotata dopo AUDIT_QUESTION_DAYS
    source_ids    TEXT[] NOT NULL DEFAULT '{}',
    latency_ms    INTEGER,
    feedback      SMALLINT CHECK (feedback IN (1, -1))   -- 1 / -1 / NULL, solo su /ask
);

CREATE INDEX IF NOT EXISTS idx_query_log_created ON query_log (created_at);