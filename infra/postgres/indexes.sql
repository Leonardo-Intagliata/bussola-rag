-- infra/postgres/indexes.sql  (eseguire dopo la prima ingestione: rag_chunks deve esistere)

-- Indice vettoriale HNSW per la similarità coseno
CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding_hnsw
    ON rag_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Indici sui metadati usati nei filtri di permesso
CREATE INDEX IF NOT EXISTS idx_rag_chunks_department ON rag_chunks (department);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_conf ON rag_chunks (confidentiality_level);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc ON rag_chunks (doc_id);

ANALYZE rag_chunks;
