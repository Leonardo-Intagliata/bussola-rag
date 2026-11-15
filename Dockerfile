# Dockerfile — immagine di rag-api (Fase 2) e del job ingest (Fase 1)
FROM python:3.12-slim

# uv dall'immagine ufficiale (in un progetto maturo fissa una versione precisa al posto di "latest")
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1) dipendenze: cambia solo quando cambiano pyproject.toml o uv.lock
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) codice dell'applicazione
COPY src ./src
RUN uv sync --frozen --no-dev

# utente non privilegiato
RUN useradd --create-home --uid 10001 appuser
USER appuser

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8080
# Il servizio ingest sovrascrive questo comando nel docker-compose.yml.
CMD ["uvicorn", "bussola.api:app", "--host", "0.0.0.0", "--port", "8080"]
