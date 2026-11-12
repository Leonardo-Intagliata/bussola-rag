# 🧭 Bussola — Assistente documentale RAG per Meridiana Componenti

> Progetto semi-reale a scopo formativo e di portfolio. *Meridiana Componenti S.p.A.* è un'azienda **fittizia**; architettura, stack e processi sono invece quelli usati in progetti aziendali reali.
> Versioni e servizi verificati a **novembre 2026**.

Bussola è un assistente che risponde in linguaggio naturale alle domande dei dipendenti usando **solo** la documentazione interna (procedure qualità, manuali macchine, policy HR, knowledge base IT), **citando le fonti** e **rispettando i permessi** di ciascun reparto.

A regime sarà raggiungibile in tre modi:
- **API REST** (FastAPI): per integrarlo in intranet, portale o chatbot;
- **Server MCP**: per usarlo da Claude Desktop, Claude Code, Langflow o qualsiasi client compatibile con il Model Context Protocol;
- **Langflow**: per prototipare visualmente nuovi flussi senza toccare il codice di produzione.

---

## Stato del progetto

| Fase | Obiettivo | Stato |
|---|---|---|
| **0 — Ambiente** | Strumenti installati, PostgreSQL + pgvector e Ollama attivi in Docker Compose | ✅ Completata |
| **1 — Dati** | Schema DB e ingestione idempotente dei documenti | ⏳ In corso |
| **2 — RAG + API** | `/search` e `/ask` con citazioni e permessi | — |
| **3 — Langflow** | Prototipo visuale e confronto dei parametri | — |
| **4 — MCP** | Server MCP + uso da Claude e da un agente LangChain | — |
| **5 — Qualità** | Valutazione (golden set), osservabilità, hardening | — |
| **6 — Cloud** | Deploy di staging su Azure **oppure** AWS | — |

**Risultato della Fase 0:** ambiente di sviluppo riproducibile con PostgreSQL 17 + pgvector e Ollama (`bge-m3`, 1024 dimensioni) in Docker Compose, con healthcheck, porte esposte solo su localhost, segreti fuori dal repository e dipendenze Python bloccate con `uv.lock`.

---

## Architettura (obiettivo)

```mermaid
flowchart LR
    subgraph Fonti
        D[PDF / DOCX / MD<br/>data/raw/&lt;reparto&gt;/&lt;riservatezza&gt;/]
    end
    subgraph Docker Compose
        I[ingest<br/>job LangChain] -->|chunk + embedding| PG[(PostgreSQL 17<br/>+ pgvector)]
        O[Ollama<br/>bge-m3] -.embedding.-> I
        API[rag-api<br/>FastAPI + LangChain] --> PG
        O -.embedding.-> API
        MCP[mcp-server<br/>MCP Python SDK 2.x] -->|HTTP| API
        LF[Langflow] -->|MCP Tools| MCP
        LF --> PG
    end
    LLM[(LLM<br/>Claude API / Ollama<br/>Foundry / Bedrock)]
    API --> LLM
    D --> I
    U1[Intranet / app] --> API
    U2[Claude Desktop / Claude Code] --> MCP
```

| Servizio | Porta locale | Ruolo | Disponibile da |
|---|---|---|---|
| `postgres` | **5433** → 5432 | Dati applicativi + vettori (pgvector) + database di Langflow | Fase 0 ✅ |
| `ollama` | 11434 | Modello di embedding locale (`bge-m3`, 1024 dimensioni) e LLM locale opzionale | Fase 0 ✅ |
| `ingest` | — | Job una tantum: carica, divide e indicizza i documenti | Fase 1 |
| `rag-api` | 8080 | Retrieval, generazione della risposta con citazioni, filtri di permesso | Fase 2 |
| `langflow` | 7860 | Prototipazione visuale dei flussi | Fase 3 |
| `mcp-server` | 8000 | Espone Bussola come tool/resource/prompt MCP (Streamable HTTP, `/mcp`) | Fase 4 |

> **Porta 5433 per PostgreSQL.** Sull'host Postgres è esposto sulla 5433 per non entrare in conflitto con un PostgreSQL già installato localmente. Dentro la rete Compose i servizi lo raggiungono come `postgres:5432`. Tutte le porte sono pubblicate solo su `127.0.0.1`.

---

## Avvio rapido (stato attuale: Fase 0)

Prerequisiti: Docker Desktop (backend WSL2) o Docker Engine con Compose v2, Git, [uv](https://docs.astral.sh/uv/), Python 3.12. Su Windows i comandi vanno lanciati in **Git Bash**.

```bash
git clone <url-del-repo> bussola-rag && cd bussola-rag
cp .env.example .env            # poi genera e inserisci password e chiavi
uv sync                         # crea .venv con le versioni fissate in uv.lock

docker compose up -d postgres ollama
docker compose exec ollama ollama pull bge-m3
docker compose ps               # postgres e ollama devono risultare "healthy"
```

Generazione delle chiavi casuali per il `.env`:

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### Verifica

```bash
# estensioni: vector e pgcrypto
docker compose exec -T postgres psql -U bussola -d bussola -c "\dx"
# tabelle: documents e query_log
docker compose exec -T postgres psql -U bussola -d bussola -c "\dt"
# embedding di prova: deve stampare 1024
curl -s http://localhost:11434/api/embed -d '{"model":"bge-m3","input":"prova"}' \
  | uv run python -c "import sys, json; print(len(json.load(sys.stdin)['embeddings'][0]))"
```

I comandi per API, ingestione, Langflow e server MCP verranno aggiunti man mano che le fasi saranno completate.

---

## Note tecniche e decisioni

- **PostgreSQL + pgvector invece di un vector DB dedicato:** un solo database per vettori, metadati, registro documenti, log di audit e permessi; disponibile come servizio gestito sia su Azure sia su AWS.
- **Script di init eseguiti una sola volta:** gli script in `infra/postgres/init/` (estensioni, schema, database di Langflow) girano solo alla prima creazione del volume `pgdata`. Per rieseguirli in sviluppo si ricrea solo quel volume (`docker volume rm bussola_pgdata`), senza toccare gli altri, ad esempio i modelli di Ollama.
- **Database separato per Langflow** con un utente dedicato: se Langflow venisse compromesso, non potrebbe leggere i dati di Bussola.
- **Fine riga LF imposta nel repository** (`.gitattributes`): gli script `.sh` montati nei container Linux non funzionano con la fine riga di Windows (CRLF).
- **Segreti solo nel `.env`**, escluso da Git; nel repository c'è solo `.env.example`.
- **Embedding locale (`bge-m3`)** in sviluppo: gratuito, buono sull'italiano, 1024 dimensioni (le stesse di Titan Text Embeddings V2 su Bedrock). Cambiare modello di embedding richiede sempre di reindicizzare.

---

## Struttura del repository (a regime)

```
bussola-rag/
├── README.md
├── .env.example
├── docker-compose.yml
├── Dockerfile                    # immagine di rag-api e ingest (fase 1)
├── pyproject.toml / uv.lock
├── infra/postgres/init/          # script eseguiti al primo avvio di Postgres
├── data/raw/<reparto>/<riservatezza>/   # documenti sorgente sintetici
├── src/bussola/
│   ├── config.py                 # impostazioni da variabili d'ambiente
│   ├── providers.py              # factory di LLM ed embedding (locale / cloud)
│   ├── vectorstore.py            # PGVectorStore + colonne di metadati
│   ├── ingest.py                 # pipeline di ingestione
│   ├── rag.py                    # retrieval filtrato + generazione con citazioni
│   ├── api.py                    # FastAPI
│   └── agent.py                  # agente LangChain che usa i tool MCP (fase 4)
├── mcp_server/                   # progetto separato, dipendenze proprie
├── flows/                        # flussi Langflow esportati in JSON
├── eval/golden_set.yaml          # domande di valutazione
└── tests/
```

La documentazione tecnica di dettaglio (setup, database, container, LangChain, Langflow, MCP, deploy cloud) verrà aggiunta nella cartella `docs/`.

---

## Stack

Python 3.12 · uv · LangChain 1.x · langchain-postgres (`PGVectorStore`) · PostgreSQL 17 + pgvector · Ollama · FastAPI · MCP Python SDK 2.x (spec MCP 2026-07-28) · Langflow 1.10+ · Docker Compose · Azure / AWS

## Licenza e note

Codice: MIT. I documenti di esempio in `data/raw` sono **sintetici**: non caricare mai documenti aziendali reali in un repository pubblico.
