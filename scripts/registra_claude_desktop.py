# scripts/registra_claude_desktop.py
"""Aggiunge (o aggiorna) il server MCP "bussola" nella configurazione di Claude Desktop (Windows).

- Non tocca le altre chiavi del file (preferenze, altri server).
- Se il JSON esistente non è valido, si ferma senza scrivere nulla.
- Prima di scrivere crea un backup accanto al file originale.

Uso, dalla radice del repository e con Claude Desktop CHIUSO:
    uv run python scripts/registra_claude_desktop.py --dry-run   # mostra il risultato, non scrive
    uv run python scripts/registra_claude_desktop.py             # scrive (con backup)
    uv run python scripts/registra_claude_desktop.py --config "C:\\percorso\\config.json"
"""

import argparse
import json
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

logging.basicConfig(level="INFO", format="%(message)s")
log = logging.getLogger("registra_claude_desktop")

NOME_SERVER = "bussola"
CARTELLA_MCP = Path(__file__).resolve().parents[1] / "mcp_server"


def trova_config() -> Path:
    """Cerca il file nei due percorsi usati da Claude Desktop su Windows."""
    candidati: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidati.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    localappdata = os.environ.get("LOCALAPPDATA")
    if localappdata:
        # versioni recenti dell'app (dicembre 2026): cartella Claude-Data
        candidati += sorted(
            Path(localappdata, "Claude-Data").glob("claude_*/claude_desktop_config.json")
        )
        # versioni precedenti installate dal Microsoft Store (pacchetto MSIX)
        candidati += sorted(
            Path(localappdata, "Packages").glob(
                "Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"
            )
        )
    esistenti = [p for p in candidati if p.is_file()]
    if len(esistenti) == 1:
        return esistenti[0]
    if not esistenti:
        sys.exit(
            "File di configurazione non trovato. Aprilo da Claude Desktop "
            "(Impostazioni -> Sviluppatore -> Modifica configurazione) "
            "e passa il percorso con --config."
        )
    elenco = "\n".join(f"  - {p}" for p in esistenti)
    sys.exit(f"Trovati più file di configurazione:\n{elenco}\nIndica quello giusto con --config.")


def leggi_config(percorso: Path) -> dict[str, Any]:
    # utf-8-sig: tollera il BOM che alcuni editor di Windows aggiungono
    testo = percorso.read_text(encoding="utf-8-sig").strip()
    if not testo:
        return {}
    try:
        dati = json.loads(testo)
    except json.JSONDecodeError as exc:
        sys.exit(f"Il file non è JSON valido ({exc}). Non ho modificato nulla.")
    if not isinstance(dati, dict):
        sys.exit("Il file non contiene un oggetto JSON. Non ho modificato nulla.")
    return dati


def voce_bussola() -> dict[str, Any]:
    uv = shutil.which("uv")
    if uv is None:
        sys.exit("Non trovo 'uv' nel PATH. Controlla con: where.exe uv")
    if not (CARTELLA_MCP / "server.py").is_file():
        sys.exit(f"Non trovo {CARTELLA_MCP / 'server.py'}: lancia lo script dalla radice del repo.")
    # Nessuna chiave qui: con --directory il server parte in mcp_server/ e legge ../.env
    return {
        "command": uv,
        "args": ["--directory", str(CARTELLA_MCP), "run", "server.py", "--transport", "stdio"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Registra Bussola in Claude Desktop")
    parser.add_argument("--config", type=Path, help="Percorso di claude_desktop_config.json")
    parser.add_argument("--dry-run", action="store_true", help="Mostra il risultato senza scrivere")
    args = parser.parse_args()

    percorso = args.config or trova_config()
    log.info("File di configurazione: %s", percorso)
    config = leggi_config(percorso)
    chiavi_prima = sorted(config)

    server = config.setdefault("mcpServers", {})
    if not isinstance(server, dict):
        sys.exit("La chiave 'mcpServers' esiste ma non è un oggetto. Non ho modificato nulla.")
    gia_presente = NOME_SERVER in server
    server[NOME_SERVER] = voce_bussola()

    risultato = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    log.info("Chiavi principali prima: %s", chiavi_prima or "(file vuoto)")
    log.info("Chiavi principali dopo:  %s", sorted(config))
    log.info("Server MCP configurati:  %s", sorted(server))

    if args.dry_run:
        log.info("\n--- Voce '%s' che verrebbe scritta ---", NOME_SERVER)
        log.info(json.dumps({NOME_SERVER: server[NOME_SERVER]}, indent=2, ensure_ascii=False))
        log.info("\nDry run: nessuna modifica salvata.")
        return

    backup = percorso.with_name(f"{percorso.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(percorso, backup)
    percorso.write_text(risultato, encoding="utf-8")
    azione = "aggiornata" if gia_presente else "aggiunta"
    log.info("Voce '%s' %s. Backup: %s", NOME_SERVER, azione, backup)


if __name__ == "__main__":
    main()
