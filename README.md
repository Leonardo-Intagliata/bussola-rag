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
| **1 — Dati** | Schema DB e ingestione idempotente dei documenti | ✅ Completata |
| **2 — RAG + API** | `/search` e `/ask` con citazioni e permessi | ✅ Completata |
| **3 — Langflow** | Prototipo visuale e confronto dei parametri | ✅ Completata |
| **4 — MCP** | Server MCP + uso da Claude e da un agente LangChain | ⏳ Prossima |
| **5 — Qualità** | Valutazione (golden set), osservabilità, hardening | — |
| **6 — Cloud** | Deploy di staging su Azure **oppure** AWS | — |

**Risultato della Fase 0:** ambiente di sviluppo riproducibile con PostgreSQL 17 + pgvector e Ollama (`bge-m3`, 1024 dimensioni) in Docker Compose, con healthcheck, porte esposte solo su localhost, segreti fuori dal repository e dipendenze Python bloccate con `uv.lock`.

**Risultato della Fase 1:** pipeline di ingestione idempotente. 20 documenti sintetici (PDF, DOCX, Markdown) vengono divisi in chunk, trasformati in embedding locali (`bge-m3`, 1024 dimensioni) e salvati in PostgreSQL + pgvector. I permessi (reparto e riservatezza) derivano dalla posizione del file e sono salvati come colonne filtrabili. Il checksum SHA-256 e gli ID deterministici evitano i duplicati, e una revisione aggiornata di una procedura sostituisce quella vecchia senza lasciare testo superato nell'indice.

**Risultato della Fase 2:** API REST (FastAPI) con `/search`, `/ask` e `/documents`. Il filtro dei permessi (reparto e livello di riservatezza) è applicato *dentro* la query vettoriale di pgvector, quindi i chunk non autorizzati non lasciano mai il database. Le risposte citano le fonti con `[n]` (titolo, percorso e pagina); se non ci sono documenti pertinenti l'LLM non viene chiamato. L'audit su `query_log` registra l'utente pseudonimizzato (hash SHA-256), il canale, le fonti e la latenza. L'LLM si sceglie da configurazione: in sviluppo un modello locale con Ollama, a costo zero (oggi `qwen3:4b-instruct-2507-q4_K_M`; la Fase 2 è stata sviluppata con `qwen3:8b`). **40 test automatici** (13 unit test e 27 di integrazione contro l'API in Docker) verificano che le domande note trovino la fonte giusta e che, su 4 profili utente × 5 domande, nessuno veda fonti fuori dal proprio perimetro; un test di controllo dimostra che il documento riservato esiste ed è visibile solo a chi ne ha diritto.

**Risultato della Fase 3:** laboratorio visuale in Langflow 1.13 (versione scelta perché fino alla 1.12.8 ci sono due CVE critiche) con login obbligatorio, CORS limitato a localhost, protezione SSRF attiva con allowlist dei soli servizi necessari (`ollama`, `postgres`) e un database dedicato `bussola_lab`, senza alcun accesso all'indice di produzione. Su un golden set di 10 domande ho confrontato tre configurazioni di chunking (500, 1000 e 1500 caratteri): la fonte giusta è sempre al primo posto (hit@4 10/10, MRR 1,00), ma con i chunk grandi il contesto passato all'LLM contiene più rumore, quindi resta 1000/150. Nel prompt lab ho iterato quattro versioni del prompt di sistema: citazioni corrette, nessun ufficio inventato e una prompt injection respinta, dopo aver verificato che la nota malevola arrivava davvero al modello (il primo test passava per caso). La versione finale è stata portata nel codice e verificata con i test di regressione. Risultati, limiti e problemi risolti sono in [`flows/README.md`](flows/README.md).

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
| `ingest` | — | Job una tantum: carica, divide e indicizza i documenti | Fase 1 ✅ |
| `rag-api` | 8080 | Retrieval, generazione della risposta con citazioni, filtri di permesso | Fase 2 ✅ |
| `langflow` | 7860 | Prototipazione visuale dei flussi | Fase 3 ✅ |
| `mcp-server` | 8000 | Espone Bussola come tool/resource/prompt MCP (Streamable HTTP, `/mcp`) | Fase 4 |

> **Porta 5433 per PostgreSQL.** Sull'host Postgres è esposto sulla 5433 per non entrare in conflitto con un PostgreSQL già installato localmente. Dentro la rete Compose i servizi lo raggiungono come `postgres:5432`. Tutte le porte sono pubblicate solo su `127.0.0.1`.

---

## Avvio rapido (stato attuale: Fase 3)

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

### Ingestione dei documenti

I documenti stanno in `data/raw/<reparto>/<riservatezza>/`: la posizione del file decide chi potrà vederlo.

- `reparto`: `qualita`, `produzione`, `hr`, `it`, `sicurezza`, `tutti`
- `riservatezza`: `pubblico` < `interno` < `riservato`

```bash
docker compose --profile tools build ingest     # solo la prima volta o dopo modifiche al codice
docker compose run --rm ingest                   # indicizza data/raw (rilanciabile: niente duplicati)
docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/indexes.sql   # dopo la prima ingestione
```

Verifica:

```bash
# documenti indicizzati (atteso: 20)
docker compose exec -T postgres psql -U bussola -d bussola -c "SELECT count(*) FROM documents;"
# chunk per reparto e livello di riservatezza (0 pubblico, 1 interno, 2 riservato)
docker compose exec -T postgres psql -U bussola -d bussola -c "SELECT department, confidentiality_level, count(*) FROM rag_chunks GROUP BY 1, 2 ORDER BY 1, 2;"
# test unitari (senza Docker)
uv run pytest -q -m "not integration"
```

Rilanciando `docker compose run --rm ingest` senza modifiche il riepilogo deve indicare `invariati=20`.

### API (Fase 2)

Nel `.env` si sceglie l'LLM: `LLM_PROVIDER=ollama`, `LLM_MODEL=qwen3:4b-instruct-2507-q4_K_M` e `LLM_NUM_CTX=4096` (locale, gratuito) oppure `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-5-5` e `ANTHROPIC_API_KEY` (a pagamento, più veloce e preciso).

```bash
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M   # solo con LLM_PROVIDER=ollama
docker compose up -d --build rag-api
docker compose ps                                 # rag-api deve risultare "healthy"
curl -s http://localhost:8080/health              # {"status":"ok"}
```

Documentazione interattiva degli endpoint: http://localhost:8080/docs

Esempio di domanda (in sviluppo l'identità dell'utente arriva dagli header `X-User-*`):

```bash
set -a; source .env; set +a
curl -s -X POST http://localhost:8080/ask \
  -H "Content-Type: application/json" -H "X-API-Key: $RAG_API_KEY" \
  -H "X-User-Id: mario.rossi" -H "X-User-Departments: qualita" -H "X-User-Clearance: interno" \
  -d '{"question": "Come si gestisce una non conformita su un lotto in uscita?"}' \
  | PYTHONUTF8=1 python -m json.tool --no-ensure-ascii
```

Test completi (gli integration test vengono saltati se `rag-api` non è attivo):

```bash
uv run pytest -q          # atteso: 40 passed
```

### Langflow (Fase 3)

```bash
docker compose up -d langflow
docker compose logs -f langflow     # attendi l'avvio sulla porta 7860, poi Ctrl+C
```

Apri http://localhost:7860 ed entra con `LANGFLOW_SUPERUSER` / `LANGFLOW_SUPERUSER_PASSWORD`. Al primo avvio crea in **Settings → Global Variables** la variabile `PG_LAB_URL` (tipo *Credential*) con valore `postgresql://langflow:<LANGFLOW_DB_PASSWORD>@postgres:5432/bussola_lab`, poi importa i flussi da `flows/` seguendo [`flows/README.md`](flows/README.md). Con 16 GB di RAM conviene accendere Langflow solo quando serve (`docker compose stop langflow` a fine sessione).

Il comando per il server MCP verrà aggiunto con la Fase 4.

---

## Note tecniche e decisioni

- **PostgreSQL + pgvector invece di un vector DB dedicato:** un solo database per vettori, metadati, registro documenti, log di audit e permessi; disponibile come servizio gestito sia su Azure sia su AWS.
- **Script di init eseguiti una sola volta:** gli script in `infra/postgres/init/` (estensioni, schema, database di Langflow) girano solo alla prima creazione del volume `pgdata`. Per rieseguirli in sviluppo si ricrea solo quel volume (`docker volume rm bussola_pgdata`), senza toccare gli altri, ad esempio i modelli di Ollama.
- **Database separato per Langflow** con un utente dedicato: se Langflow venisse compromesso, non potrebbe leggere i dati di Bussola.
- **Fine riga LF imposta nel repository** (`.gitattributes`): gli script `.sh` montati nei container Linux non funzionano con la fine riga di Windows (CRLF).
- **Segreti solo nel `.env`**, escluso da Git; nel repository c'è solo `.env.example`.
- **Permessi decisi dalla posizione del file** e salvati come colonne vere (`department`, `confidentiality_level`), non dentro un JSON: così il filtro di permesso è una normale clausola `WHERE` nella stessa query della ricerca vettoriale.
- **Ingestione idempotente:** checksum SHA-256 per file (invariato → saltato, cambiato → reindicizzato) e ID dei chunk deterministici (`uuid5`). Il file nuovo viene letto prima di cancellare i vecchi chunk: se è illeggibile, l'indice resta alla revisione precedente.
- **Ingestione eseguita in Docker:** `langchain-postgres` usa psycopg in modalità async, che su Windows non funziona con l'event loop predefinito; nel container Linux il problema non esiste. Il job `ingest` usa la stessa immagine che userà `rag-api` e monta `data/` in sola lettura, così l'immagine non contiene mai documenti.
- **Documenti di test inclusi apposta:** due documenti riservati (per i test sui permessi), una procedura con due revisioni (`data/revisioni/`, per l'aggiornamento incrementale) e una FAQ che contiene un tentativo di prompt injection (per verificare che Bussola tratti i documenti come dati, non come istruzioni).
- **Filtro dei permessi nel retrieval, non dopo:** reparto e livello diventano una clausola `WHERE` della stessa query vettoriale. Se si filtrasse dopo, i chunk non autorizzati passerebbero comunque per la memoria del processo e potrebbero finire nel prompt per errore.
- **Nessuna chiamata all'LLM senza fonti:** se il retrieval non trova documenti autorizzati, l'API risponde con un messaggio fisso. Zero costi e nessuna possibilità di allucinazione nel caso più a rischio.
- **Documenti trattati come dati non fidati:** il contesto è delimitato da tag `<documento>` e il testo dei chunk non può chiudere il tag; il prompt di sistema ordina di ignorare qualsiasi istruzione presente nei documenti.
- **Identità dagli header solo in sviluppo:** chiunque abbia l'API key può dichiarare reparto e livello. In produzione (Fase 6) l'identità arriverà da un token firmato dell'identity provider (Entra ID o Cognito).
- **LLM intercambiabile da configurazione** (`init_chat_model` di LangChain). Con Ollama il ragionamento visibile dei modelli "thinking" è disattivato (`reasoning=False`) e il contesto è configurabile con `LLM_NUM_CTX` (4096 token in sviluppo: 6 chunk più il prompt stanno in circa 2.500 token).
- **Modello locale dimensionato sulla memoria disponibile:** in sviluppo si usa `qwen3:4b-instruct-2507-q4_K_M` perché Langflow, Ollama e Postgres devono stare insieme nel budget di memoria di Docker (circa 7,6 GB su un PC da 16 GB). Con `qwen3:8b` e Langflow acceso il processo del modello veniva terminato per memoria esaurita (`unexpected EOF`): il problema è emerso dai test di regressione ed è stato diagnosticato con i log e `docker stats`. Si usa il tag completo della variante *instruct*: il tag generico `qwen3:4b` punta alla variante *thinking*, che ragiona anche con il ragionamento disattivato. In produzione l'LLM è un servizio cloud e si cambia solo da configurazione.
- **Embedding locale (`bge-m3`)** in sviluppo: gratuito, buono sull'italiano, 1024 dimensioni (le stesse di Titan Text Embeddings V2 su Bedrock). Cambiare modello di embedding richiede sempre di reindicizzare.

---

## Struttura del repository (a regime)

```
bussola-rag/
├── README.md
├── .env.example
├── docker-compose.yml
├── Dockerfile                    # immagine del job ingest (fase 1) e di rag-api (fase 2)
├── pyproject.toml / uv.lock
├── infra/postgres/init/          # script eseguiti al primo avvio di Postgres
├── infra/postgres/indexes.sql    # indici HNSW e sui metadati (dopo la prima ingestione)
├── data/raw/<reparto>/<riservatezza>/   # documenti sorgente sintetici
├── data/revisioni/               # revisioni successive, per provare l'aggiornamento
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

Python 3.12 · uv · LangChain 1.x · langchain-postgres (`PGVectorStore`) · PostgreSQL 17 + pgvector · Ollama · FastAPI · MCP Python SDK 2.x (spec MCP 2026-07-28) · Langflow 1.13 · Docker Compose · Azure / AWS

## Licenza e note

Codice: MIT. I documenti di esempio in `data/raw` sono **sintetici**: non caricare mai documenti aziendali reali in un repository pubblico.
