# src/bussola/config.py
"""Impostazioni di Bussola, lette solo da variabili d'ambiente (e dal file .env in sviluppo)."""

from functools import lru_cache
from typing import Any

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ordine crescente di riservatezza: la posizione nella lista è il livello numerico
# salvato nella colonna confidentiality_level (0 pubblico, 1 interno, 2 riservato).
CLEARANCE_LEVELS = ["pubblico", "interno", "riservato"]

# Chiave dell'API: niente valori noti (segnaposto del .env.example o vecchi default) e lunghezza
# minima. Generarla con: python -c "import secrets; print(secrets.token_urlsafe(32))"
MIN_API_KEY_LENGTH = 32
WEAK_API_KEYS = {"dev-only", "genera_una_chiave_lunga_casuale"}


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

    # Facoltativa qui perché l'ingestione non la usa (minimo privilegio); l'API la pretende
    # all'avvio con api_key(). SecretStr la nasconde da log e repr.
    rag_api_key: SecretStr | None = None
    log_level: str = "INFO"

    @field_validator("retrieval_max_distance", mode="before")
    @classmethod
    def _vuota_vuol_dire_spenta(cls, value: Any) -> Any:
        # Docker Compose passa "" quando la variabile non è nel .env: equivale a "nessuna soglia"
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def api_key(self) -> str:
        """Restituisce la chiave dell'API o si ferma subito (fail fast) se manca o è debole."""
        value = self.rag_api_key.get_secret_value().strip() if self.rag_api_key else ""
        if len(value) < MIN_API_KEY_LENGTH or value in WEAK_API_KEYS:
            raise ValueError(
                f"RAG_API_KEY mancante o debole: servono almeno {MIN_API_KEY_LENGTH} caratteri "
                "casuali, diversi dal segnaposto del .env.example."
            )
        return value

    @property
    def psycopg_dsn(self) -> str:
        """DSN per psycopg 'puro' (senza il prefisso del driver SQLAlchemy)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
