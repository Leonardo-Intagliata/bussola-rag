# src/bussola/config.py
"""Impostazioni di Bussola, lette solo da variabili d'ambiente (e dal file .env in sviluppo)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Ordine crescente di riservatezza: la posizione nella lista è il livello numerico
# salvato nella colonna confidentiality_level (0 pubblico, 1 interno, 2 riservato).
CLEARANCE_LEVELS = ["pubblico", "interno", "riservato"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://bussola:bussola@localhost:5433/bussola"
    vector_table: str = "rag_chunks"

    embedding_provider: str = "ollama"
    embedding_model: str = "bge-m3"
    embedding_dim: int = 1024
    ollama_base_url: str = "http://localhost:11434"

    llm_provider: str = "anthropic"
    llm_model: str = "claude-sonnet-5-5"
    # Finestra di contesto per i modelli locali (Ollama): 6 chunk + prompt stanno in ~2.500 token.
    # Più è alta, più memoria occupa la cache del modello.
    llm_num_ctx: int = 4096
    retrieval_k: int = 6
    # Distanza coseno massima di un chunk dalla domanda (0 = identico, 1 = nessuna relazione).
    # None = soglia spenta. Il valore si sceglie con scripts/calibra_soglia.py, non a occhio.
    retrieval_max_distance: float | None = None

    rag_api_key: str = "dev-only"
    log_level: str = "INFO"

    @property
    def psycopg_dsn(self) -> str:
        """DSN per psycopg 'puro' (senza il prefisso del driver SQLAlchemy)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
