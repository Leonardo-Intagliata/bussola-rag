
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

-- Log di audit: chi ha chiesto cosa e con quali fonti
CREATE TABLE IF NOT EXISTS query_log (
    id            BIGSERIAL PRIMARY KEY,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_hash     TEXT NOT NULL,                  -- hash dell'identità, non il nome
    channel       TEXT NOT NULL,                  -- api | mcp | langflow
    question      TEXT NOT NULL,
    source_ids    TEXT[] NOT NULL DEFAULT '{}',
    latency_ms    INTEGER,
    feedback      SMALLINT                        -- 1 / -1 / NULL
);

CREATE INDEX IF NOT EXISTS idx_query_log_created ON query_log (created_at);