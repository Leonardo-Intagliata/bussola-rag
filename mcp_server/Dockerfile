# mcp_server/Dockerfile
# Versioni fissate, le stesse del Dockerfile di rag-api (aggiornamenti via Dependabot)
FROM ghcr.io/astral-sh/uv:0.13.14 AS uv
FROM python:3.12.16-slim

# uv dall'immagine ufficiale, dallo stadio "uv" qui sopra
COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1) dipendenze: lo strato cambia solo quando cambiano pyproject.toml o uv.lock
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) codice del server
COPY server.py ./

# utente non privilegiato
RUN useradd --create-home --uid 10001 appuser
USER appuser

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

# 0.0.0.0 dentro il container, altrimenti gli altri container non lo raggiungono.
# Verso l'esterno lo limita il "127.0.0.1:8000:8000" del compose; gli header Host
# accettati li limita TransportSecuritySettings in server.py.
CMD ["python", "server.py", "--transport", "http", "--host", "0.0.0.0", "--port", "8000"]
