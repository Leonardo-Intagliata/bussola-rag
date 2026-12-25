# Runbook di Bussola

Cosa fare quando qualcosa va storto, e le operazioni di manutenzione. I comandi vanno lanciati in **Git Bash**, dalla radice del repository, con lo **staging** acceso. In sviluppo vale lo stesso, con `docker compose` al posto di `bash scripts/staging.sh`.

| Situazione | Sezione |
|---|---|
| Accendere, spegnere, controllare | [1](#1-accendere-spegnere-controllare) |
| Bussola non risponde o risponde con un errore | [2](#2-bussola-non-risponde) |
| Ricerche vuote o indice rovinato | [3](#3-indice-vuoto-o-rovinato) |
| Un documento va tolto subito | [4](#4-togliere-subito-un-documento) |
| Una chiave o una password è da cambiare | [5](#5-cambiare-chiavi-e-password) |
| Backup, prova di ripristino, pianificazione | [6](#6-backup) |
| Ripristinare il database | [7](#7-ripristinare-il-database) |
| Smontare tutto | [8](#8-teardown) |

## 1. Accendere, spegnere, controllare

```bash
bash scripts/staging.sh up -d                     # prima: Docker Desktop su "Engine running"
uv run python scripts/emetti_token.py mcp         # token per Claude Desktop, vale 8 ore
bash scripts/staging.sh ps                        # tutti "healthy", caddy "running"
curl -s --cacert secrets/caddy_root.crt https://localhost:8443/health     # {"status":"ok"}
bash scripts/staging.sh stop                      # spegne; i dati restano nei volumi
```

## 2. Bussola non risponde

```bash
bash scripts/staging.sh ps
bash scripts/staging.sh logs --tail 50 rag-api
bash scripts/staging.sh logs --tail 50 ollama
```

| Sintomo | Causa probabile | Cosa fare |
|---|---|---|
| `401` "Token mancante o non valido" | Token scaduto. Il motivo è nei log di `rag-api` (`Token rifiutato: …`) | Emettere un token nuovo (sezione 1) |
| `401` con `ImmatureSignatureError` nei log | Orologio di Docker indietro, di solito dopo una sospensione del PC | Confrontare `date -u` e `docker run --rm alpine date -u`; oltre 30 s riavviare Docker Desktop |
| `401` "API key non valida" | Il client usa una chiave vecchia | Controllare `RAG_API_KEY` nel `.env`, poi riavviare il client |
| `429` | Limite di richieste per utente | Aspettare i secondi indicati in `Retry-After` |
| `503` | Troppe risposte in corso: l'LLM su CPU ne elabora una alla volta | Riprovare dopo 15 s |
| `502` da Caddy | `rag-api` ferma o in avvio | Leggere i suoi log; `bash scripts/staging.sh up -d` |
| Una modifica al Caddyfile non ha effetto | Caddy lo legge solo all'avvio | `bash scripts/staging.sh restart caddy` |
| Risposte lentissime o timeout | LLM in caricamento o poca memoria | `docker stats --no-stream`; chiudere altri programmi |
| `ollama` si riavvia, "out of memory" nei log | Memoria esaurita | Verificare nel compose `LLAMA_ARG_CACHE_RAM: "0"`; `bash scripts/staging.sh restart ollama` |
| "certificato non attendibile" | La CA di Caddy è cambiata (volume ricreato) | `bash scripts/staging.sh cp caddy:/data/caddy/pki/authorities/local/root.crt secrets/caddy_root.crt` |
| Claude Desktop non raggiunge Bussola | Il server MCP legge il `.env` solo all'avvio | Chiudere Claude Desktop dall'icona di sistema (*Quit*) e riaprirlo |

Ogni risposta dell'API ha un header `X-Request-ID`: cercandolo nei log si trova la riga di quella richiesta.

## 3. Indice vuoto o rovinato

I documenti originali sono in `data/raw`, quindi l'indice si può sempre ricostruire. Il registro delle domande non viene toccato.

```bash
bash scripts/staging.sh run --rm ingest python -m bussola.ingest --path /app/data/raw --force
bash scripts/staging.sh exec -T postgres psql -U bussola -d bussola < infra/postgres/indexes.sql
bash scripts/staging.sh restart rag-api
```

**Verifica:** l'ingestione termina con `errori=0`; `uv run python eval/run_eval.py --solo-search` dà 0 violazioni e hit@k 30/30 (poi `git restore eval/report.md`).

## 4. Togliere subito un documento

La cartella `data/raw` è la fonte di verità: ciò che non c'è più viene tolto dall'indice alla prima ingestione. Per cambiarne solo i permessi, spostare il file nella cartella giusta (`<reparto>/<riservatezza>/`) e fare lo stesso.

```bash
rm "data/raw/hr/interno/esempio.pdf"              # il percorso del documento
bash scripts/staging.sh run --rm ingest           # atteso: rimossi=1 errori=0
```

**Attenzione:** il documento resta nei backup finché non vengono sostituiti (14 giorni) e nella storia di Git. Se non deve proprio esistere più, dopo l'ingestione creare un backup nuovo e cancellare quelli vecchi.

## 5. Cambiare chiavi e password

Per generare un valore: `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"`. Dopo ogni cambio provare una domanda da Claude Desktop.

- **`RAG_API_KEY`:** cambiarla nel `.env`, poi `bash scripts/staging.sh up -d --force-recreate --no-deps rag-api` e riavviare Claude Desktop.
- **`AUDIT_HMAC_KEY`:** stesso comando. Cambiano gli pseudonimi: le domande vecchie non sono più collegabili a quelle nuove e non si può più votarle. Va cambiata se è stata esposta, non di routine.
- **Chiavi JWT** (tutti i token emessi smettono di valere; è anche il modo di revocarli in emergenza):

  ```bash
  uv run python scripts/emetti_token.py chiavi --forza
  bash scripts/staging.sh restart rag-api
  uv run python scripts/emetti_token.py mcp
  ```
- **Password dei ruoli del database** (`API_DB_PASSWORD`, `INGEST_DB_PASSWORD`, `AUDIT_DB_PASSWORD`): cambiarle nel `.env`, poi

  ```bash
  bash scripts/staging.sh up -d --force-recreate --no-deps --wait postgres
  bash scripts/staging.sh exec -T postgres bash /docker-entrypoint-initdb.d/05_ruoli.sh
  bash scripts/staging.sh up -d --force-recreate --no-deps rag-api
  ```

## 6. Backup

```bash
uv run python scripts/backup.py giornaliero       # conservazione dell'audit, backup e prova di ripristino
uv run python scripts/backup.py backup            # solo il backup
uv run python scripts/backup.py prova             # solo la prova, sull'ultimo backup
```

- **Dove:** `~/bussola-backup` (su Windows `C:\Users\<nome>\bussola-backup`), gli ultimi 14. Si cambia nel `.env` con `BACKUP_DIR` e `BACKUP_DA_TENERE`. Con `BACKUP_COPIA_DIR` se ne salva una seconda copia, ad esempio su un altro disco: senza, un guasto del disco del PC porta via anche i backup.
- **Cosa contiene:** il database `bussola`, cioè documenti, indice e registro delle domande. Non contiene `.env`, `secrets/`, i modelli di Ollama e i dati di Langflow (i flussi sono in `flows/`).
- **Riservatezza:** i file sono in chiaro, documenti riservati compresi. Il testo di una domanda viene svuotato dopo 30 giorni, ma può restare nei backup per altri 14.
- **La prova** ripristina il backup in un database temporaneo, confronta le righe, esegue una ricerca vettoriale e cancella tutto. I dati veri non vengono toccati.

**Pianificazione** ogni giorno alle 21:00, con l'Utilità di pianificazione di Windows:

```bash
powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1              # attiva
powershell.exe -Command "Start-ScheduledTask -TaskName 'Bussola - backup giornaliero'" # prova subito
tail -5 ~/bussola-backup/backup.log                                                    # esito
powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1 -Rimuovi     # disattiva
```

Se il PC è spento, il backup parte appena possibile. Se invece è acceso ma Docker o Postgres sono fermi, quel giorno **non viene fatto** e nel log resta l'errore.

## 7. Ripristinare il database

Riporta documenti, indice e registro al momento del backup: ciò che è arrivato dopo va perso.

```bash
ls ~/bussola-backup                                                      # scegliere il file
cp ~/bussola-backup/bussola_AAAAMMGG_HHMMSS.dump ~/da_ripristinare.dump  # copia al sicuro dalla rotazione
bash scripts/staging.sh stop rag-api
bash scripts/staging.sh exec -T postgres pg_restore -U bussola -d bussola --clean --if-exists --single-transaction --exit-on-error < ~/da_ripristinare.dump
bash scripts/staging.sh up -d
```

`--single-transaction` rende l'operazione "tutto o niente": in caso di errore il database resta com'era.

**Volume perso o PC nuovo:** servono anche il repository, il `.env` e `secrets/`. Avviare prima `bash scripts/staging.sh up -d --wait postgres ollama` (crea schema e ruoli), poi il `pg_restore` qui sopra, poi `up -d`. I modelli si riscaricano con `bash scripts/staging.sh exec ollama ollama pull bge-m3` e lo stesso comando per il modello in `LLM_MODEL`.

**Verifica:** `uv run python eval/run_eval.py --solo-search` dà 0 violazioni e hit@k 30/30 (poi `git restore eval/report.md`). Alla fine `rm ~/da_ripristinare.dump`.

## 8. Teardown

```bash
powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1 -Rimuovi
bash scripts/staging.sh --profile lab down        # toglie container e rete; i dati restano nei volumi
```

⚠️ **Definitivo:** aggiungendo `-v` si cancellano anche i volumi, cioè database, modelli, CA di Caddy e dati di Langflow. Prima fare un backup.

```bash
bash scripts/staging.sh --profile lab down -v
```

Restano da cancellare a mano `~/bussola-backup`, `secrets/` e `.env`. Per liberare spazio senza toccare i dati: `docker builder prune`. **Mai** `docker volume prune` o `docker system prune --volumes`.
