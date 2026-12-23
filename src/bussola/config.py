# src/bussola/config.py
"""Impostazioni di Bussola, lette solo da variabili d'ambiente (e dal file .env in sviluppo)."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ordine crescente di riservatezza: la posizione nella lista è il livello numerico
# salvato nella colonna confidentiality_level (0 pubblico, 1 interno, 2 riservato).
CLEARANCE_LEVELS = ["pubblico", "interno", "riservato"]

# Segreti (chiave dell'API, segreto dell'audit): niente valori noti (segnaposto del .env.example
# o vecchi default) e lunghezza minima.
# Generarli con: python -c "import secrets; print(secrets.token_urlsafe(32))"
MIN_API_KEY_LENGTH = 32
WEAK_API_KEYS = {"dev-only", "genera_una_chiave_lunga_casuale"}


def _strong_secret(secret: SecretStr | None, name: str) -> str:
    """Restituisce il segreto o si ferma subito (fail fast) se manca o è debole."""
    value = secret.get_secret_value().strip() if secret else ""
    if len(value) < MIN_API_KEY_LENGTH or value in WEAK_API_KEYS:
        raise ValueError(
            f"{name} mancante o debole: servono almeno {MIN_API_KEY_LENGTH} caratteri "
            "casuali, diversi dal segnaposto del .env.example."
        )
    return value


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
    # "json" nel container (una riga per evento, con request_id), "text" in sviluppo dall'host
    log_format: Literal["json", "text"] = "text"

    # Audit (query_log). Il segreto pseudonimizza l'utente con HMAC: facoltativo qui perché
    # l'ingestione non lo usa, l'API lo pretende all'avvio con audit_key().
    audit_hmac_key: SecretStr | None = None
    # Dopo quanti giorni si svuota il testo delle domande e si cancella la riga (bussola.audit).
    audit_question_days: int = Field(default=30, ge=1)
    audit_retention_days: int = Field(default=180, ge=1)

    # Limiti di rag-api (ratelimit.py): richieste per utente al minuto, domande elaborate insieme
    # (l'LLM su CPU ne gestisce una alla volta) e dimensione massima del corpo della richiesta.
    rate_limit_ask_per_minute: int = Field(default=10, ge=1)
    rate_limit_other_per_minute: int = Field(default=60, ge=1)  # /search, /feedback, /documents
    ask_max_concurrent: int = Field(default=2, ge=1)
    max_body_bytes: int = Field(default=16_384, ge=1_024)

    # Identità dell'utente (auth.py, Fase 6.1).
    # headers = SOLO SVILUPPO: reparti e livello li dichiara il client negli header X-User-*.
    # jwt = token RS256 firmato (staging): gli header X-User-* vengono ignorati.
    auth_mode: Literal["headers", "jwt"] = "headers"
    jwt_issuer: str = Field(default="bussola-dev", min_length=1)
    jwt_audience: str = Field(default="bussola-api", min_length=1)
    # Durata massima accettata (exp - iat), anche per un token firmato correttamente
    jwt_max_ttl_minutes: int = Field(default=720, ge=1, le=1440)
    # rag-api usa la chiave pubblica (verifica). La privata serve solo sull'host
    # (scripts/emetti_token.py, valutazione, test) e non entra mai in un container.
    # Percorsi relativi alla radice del repository; nel container il compose passa i suoi.
    jwt_public_key_file: Path = Path("secrets/public/jwt_public.pem")
    jwt_private_key_file: Path = Path("secrets/private/jwt_private.pem")

    @field_validator("retrieval_max_distance", mode="before")
    @classmethod
    def _vuota_vuol_dire_spenta(cls, value: Any) -> Any:
        # Docker Compose passa "" quando la variabile non è nel .env: equivale a "nessuna soglia"
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _retention_coerente(self) -> Self:
        if self.audit_question_days > self.audit_retention_days:
            raise ValueError("AUDIT_QUESTION_DAYS non può superare AUDIT_RETENTION_DAYS")
        return self

    def api_key(self) -> str:
        """Restituisce la chiave dell'API o si ferma subito (fail fast) se manca o è debole."""
        return _strong_secret(self.rag_api_key, "RAG_API_KEY")

    def audit_key(self) -> bytes:
        """Segreto per l'HMAC dell'audit: robusto e diverso dalla chiave dell'API.

        Due segreti distinti: chi conosce la chiave dell'API (es. il server MCP) non deve poter
        ricalcolare gli pseudonimi del registro.
        """
        value = _strong_secret(self.audit_hmac_key, "AUDIT_HMAC_KEY")
        if self.rag_api_key and value == self.rag_api_key.get_secret_value().strip():
            raise ValueError("AUDIT_HMAC_KEY deve essere diversa da RAG_API_KEY")
        return value.encode()

    @property
    def psycopg_dsn(self) -> str:
        """DSN per psycopg 'puro' (senza il prefisso del driver SQLAlchemy)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
