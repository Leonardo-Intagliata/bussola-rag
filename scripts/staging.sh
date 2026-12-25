#!/usr/bin/env bash
# scripts/staging.sh — Docker Compose con il profilo staging (Fase 6.4).
# Uso (Git Bash, da qualunque cartella del repository):
#   bash scripts/staging.sh up -d --build      # avvia lo staging (sostituisce lo stack di sviluppo)
#   bash scripts/staging.sh ps
#   bash scripts/staging.sh logs --tail 50 rag-api
#   bash scripts/staging.sh run --rm ingest    # job con le stesse regole dello staging
#   bash scripts/staging.sh stop               # ferma; i dati restano nei volumi
set -euo pipefail
cd "$(dirname "$0")/.."
# Git Bash: niente conversione automatica di percorsi come "/run/..." o "caddy:/data/..."
export MSYS_NO_PATHCONV=1
compose=(docker compose -f docker-compose.yml -f docker-compose.staging.yml)
# langflow e mcp-server sono esclusi dallo staging (profilo "lab"), ma "up" non ferma quelli già
# avviati con lo stack di sviluppo: resterebbero pubblicati sulle porte 7860 e 8000.
if [ "${1:-}" = "up" ]; then
    "${compose[@]}" stop langflow mcp-server
fi
exec "${compose[@]}" "$@"
