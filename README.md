# 🧭 Bussola — Assistente documentale RAG per Meridiana Componenti

[![CI](https://github.com/Leonardo-Intagliata/bussola-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/Leonardo-Intagliata/bussola-rag/actions/workflows/ci.yml)
> Progetto semi-reale a scopo formativo e di portfolio. *Meridiana Componenti S.p.A.* è un'azienda **fittizia**; architettura, stack e processi sono invece quelli usati in progetti aziendali reali.
> Versioni e servizi verificati a **dicembre 2026**.

Bussola è un assistente che risponde in linguaggio naturale alle domande dei dipendenti usando **solo** la documentazione interna (procedure qualità, manuali macchine, policy HR, knowledge base IT), **citando le fonti** e **rispettando i permessi** di ciascun reparto.

È raggiungibile in tre modi:
- **API REST** (FastAPI): per integrarlo in intranet, portale o chatbot;
- **Server MCP**: per usarlo da Claude Desktop, da un agente LangChain o da qualsiasi client compatibile con il Model Context Protocol;
- **Langflow**: per prototipare visualmente nuovi flussi senza toccare il codice di produzione.

---

## Stato del progetto

| Fase | Obiettivo | Stato |
|---|---|---|
| **0 — Ambiente** | Strumenti installati, PostgreSQL + pgvector e Ollama attivi in Docker Compose | ✅ Completata |
| **1 — Dati** | Schema DB e ingestione idempotente dei documenti | ✅ Completata |
| **2 — RAG + API** | `/search` e `/ask` con citazioni e permessi | ✅ Completata |
| **3 — Langflow** | Prototipo visuale e confronto dei parametri | ✅ Completata |
| **4 — MCP** | Server MCP + uso da Claude e da un agente LangChain | ✅ Completata |
| **5 — Qualità** | Valutazione (golden set), osservabilità, hardening | ✅ Completata |
| **6 — Staging locale** | HTTPS, identità da token, segreti, backup con ripristino provato, runbook | ✅ Completata |

**Risultato della Fase 0:** ambiente di sviluppo riproducibile con PostgreSQL 17 + pgvector e Ollama (`bge-m3`, 1024 dimensioni) in Docker Compose, con healthcheck, porte esposte solo su localhost, segreti fuori dal repository e dipendenze Python bloccate con `uv.lock`.

**Risultato della Fase 1:** pipeline di ingestione idempotente. 20 documenti sintetici (PDF, DOCX, Markdown) vengono divisi in chunk, trasformati in embedding locali (`bge-m3`, 1024 dimensioni) e salvati in PostgreSQL + pgvector. I permessi (reparto e riservatezza) derivano dalla posizione del file e sono salvati come colonne filtrabili. Il checksum SHA-256 e gli ID deterministici evitano i duplicati, e una revisione aggiornata di una procedura sostituisce quella vecchia senza lasciare testo superato nell'indice.

**Risultato della Fase 2:** API REST (FastAPI) con `/search`, `/ask` e `/documents`. Il filtro dei permessi (reparto e livello di riservatezza) è applicato *dentro* la query vettoriale di pgvector, quindi i chunk non autorizzati non lasciano mai il database. Le risposte citano le fonti con `[n]` (titolo, percorso e pagina); se non ci sono documenti pertinenti l'LLM non viene chiamato. L'audit su `query_log` registra l'utente pseudonimizzato (hash SHA-256; dalla Fase 5 HMAC con chiave segreta), il canale, le fonti e la latenza. L'LLM si sceglie da configurazione: in sviluppo un modello locale con Ollama, a costo zero (oggi `qwen3:4b-instruct-2507-q4_K_M`; la Fase 2 è stata sviluppata con `qwen3:8b`). **40 test automatici** (13 unit test e 27 di integrazione contro l'API in Docker) verificano che le domande note trovino la fonte giusta e che, su 4 profili utente × 5 domande, nessuno veda fonti fuori dal proprio perimetro; un test di controllo dimostra che il documento riservato esiste ed è visibile solo a chi ne ha diritto.

**Risultato della Fase 3:** laboratorio visuale in Langflow 1.13 (versione scelta perché fino alla 1.12.8 ci sono due CVE critiche) con login obbligatorio, CORS limitato a localhost, protezione SSRF attiva con allowlist dei soli servizi necessari (`ollama`, `postgres`) e un database dedicato `bussola_lab`, senza alcun accesso all'indice di produzione. Su un golden set di 10 domande ho confrontato tre configurazioni di chunking (500, 1000 e 1500 caratteri): la fonte giusta è sempre al primo posto (hit@4 10/10, MRR 1,00), ma con i chunk grandi il contesto passato all'LLM contiene più rumore, quindi resta 1000/150. Nel prompt lab ho iterato quattro versioni del prompt di sistema: citazioni corrette, nessun ufficio inventato e una prompt injection respinta, dopo aver verificato che la nota malevola arrivava davvero al modello (il primo test passava per caso). La versione finale è stata portata nel codice e verificata con i test di regressione. Risultati, limiti e problemi risolti sono in [`flows/README.md`](flows/README.md).

**Risultato della Fase 4:** Bussola è un **server MCP** in sola lettura (MCP Python SDK 2.x, Streamable HTTP *stateless*) con due tool (`cerca_documenti`, `chiedi_a_bussola`), una resource (`bussola://documenti`) e un prompt (`riassunto_procedura`). Il server è un adattatore sottile sopra l'API: retrieval, permessi e audit restano in un solo posto. Verificato in MCP Inspector sia con la revisione del protocollo **2026-07-28** (nessun handshake né sessione: header `MCP-Protocol-Version` su ogni richiesta) sia con quella precedente, e usato da **Claude Desktop** (stdio) e da un **agente LangChain** (`src/bussola/agent.py`) che diventa a sua volta client MCP e compone risposte da più ricerche. Durante la fase ho reso le risposte più affidabili: vengono mostrate solo le fonti effettivamente citate; l'ufficio a cui rivolgersi quando manca la risposta è scelto da una chiamata separata che vede solo la domanda (prima il modello da 4B si lasciava influenzare dal reparto dei documenti); una **soglia di distanza calibrata sui dati** (0,55: sul golden set le fonti giuste stanno sotto 0,50, le domande senza risposta sopra 0,60; ricalibrata a 0,56 nella Fase 5) evita che le domande fuori perimetro arrivino all'LLM con documenti non pertinenti. Una revisione di sicurezza ha corretto quattro problemi: un file spostato da `interno/` a `riservato/` restava visibile con i vecchi permessi (ora l'ingestione toglie dall'indice i file spostati o cancellati), l'API partiva con una chiave di default, il filtro anti-injection non copriva le varianti del tag `<documento>` e i container ricevevano tutto il `.env` (ora solo le variabili che servono). Ogni correzione ha un test che dimostra il problema.

**Risultato della Fase 5:** Bussola è misurata, protetta e osservabile. Un **golden set di 40 domande** (dirette, con codici, revisioni, multi-documento, permessi, prompt injection, senza risposta e fuori tema) alimenta `eval/run_eval.py`, che scrive [`eval/report.md`](eval/report.md): **0 violazioni dei permessi**, fonte giusta tra i primi 6 risultati in 30 domande su 30 (MRR 0,96), 35 risposte su 40 corrette in tutti i controlli; le 5 incomplete sono dettagli omessi dal modello locale da 4B, non informazioni inventate. La valutazione ha fatto emergere due problemi reali: una domanda faceva uscire una password da un documento "avvelenato" (ora le righe sospette vengono rimosse in ingestione e il prompt vieta di riportare credenziali) e Ollama veniva terminato per memoria esaurita a metà valutazione (la cache dei prompt di llama.cpp riservava 8 GiB in una VM da 7,6 GB: disattivata, la memoria resta stabile a 4,75 GiB). La soglia di distanza è stata ricalibrata sui dati (0,56). L'audit pseudonimizza gli utenti con **HMAC** e una chiave segreta, svuota il testo delle domande dopo 30 giorni, cancella le righe dopo 180 e raccoglie il feedback 👍/👎 solo sulle proprie risposte. Ogni servizio usa un **ruolo PostgreSQL con il minimo privilegio**, verificato da 17 test (compreso il fatto che Langflow non può più collegarsi al database di Bussola). L'API ha limiti per utente (429), sulle risposte in parallelo (503) e sulla dimensione delle richieste (413), log JSON con request id, `/metrics` e query SQL di monitoraggio. Il repository è su GitHub con CI (lint, test, build delle immagini) e Dependabot; le immagini Docker hanno versioni fissate e `langchain-community` è stato sostituito da loader propri (9 pacchetti in meno). La ricerca ibrida per i codici, facoltativa, non è stata fatta perché il report non mostra il problema: le 6 domande con codici trovano la fonte al primo posto.

**Risultato della Fase 6:** uno **staging locale** con gli stessi controlli di un ambiente cloud, a costo zero (il deploy su Azure o AWS è stato progettato ma non eseguito, per i costi). L'identità arriva solo da un **token JWT RS256**: reparti e livello sono claim firmati e gli header dichiarati dal client vengono ignorati. L'unico ingresso è **HTTPS** tramite Caddy; API, database e modelli non hanno porte sull'host. Chiavi e password sono **Docker secrets**, non variabili d'ambiente. Il database ha un **backup giornaliero** che viene ripristinato ogni volta in un database temporaneo per dimostrare che funziona, e un [runbook](docs/runbook.md) descrive guasti, rotazione delle chiavi, ripristino e teardown. Ollama e pgvector 1.0 sono stati aggiornati solo dopo averli misurati sul golden set. Una revisione separata del codice, condotta con un agente AI, ha trovato e fatto correggere sette difetti, tra cui segreti che potevano finire nei log in caso di configurazione sbagliata. In modalità token la valutazione conferma **0 violazioni dei permessi** e la fonte giusta tra i primi 6 risultati in 30 domande su 30.

---

## Architettura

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
        MCP[mcp-server<br/>MCP Python SDK 2.x] -->|HTTP + API key| API
        LF[Langflow<br/>laboratorio] --> PG
        AJ[audit-job<br/>conservazione audit] --> PG
    end
    LLM[(LLM<br/>Claude API / Ollama<br/>Foundry / Bedrock)]
    API --> LLM
    D --> I
    U1[Intranet / app] -->|HTTPS + token, staging| CA[Caddy]
    CA --> API
    U2[Claude Desktop] -->|MCP stdio| MCP
    AG[Agente LangChain<br/>agent.py] -->|MCP Streamable HTTP| MCP
    AG --> LLM
```

| Servizio | Porta locale | Ruolo | Disponibile da |
|---|---|---|---|
| `postgres` | **5433** → 5432 | Dati applicativi + vettori (pgvector) + database di Langflow; un ruolo con il minimo privilegio per ogni servizio | Fase 0 ✅ |
| `ollama` | 11434 | Modello di embedding locale (`bge-m3`, 1024 dimensioni) e LLM locale opzionale | Fase 0 ✅ |
| `ingest` | — | Job una tantum: carica, divide e indicizza i documenti | Fase 1 ✅ |
| `rag-api` | 8080 | Retrieval, generazione della risposta con citazioni, filtri di permesso | Fase 2 ✅ |
| `langflow` | 7860 | Prototipazione visuale dei flussi | Fase 3 ✅ |
| `mcp-server` | 8000 | Espone Bussola come tool/resource/prompt MCP (Streamable HTTP, `/mcp`) | Fase 4 ✅ |
| `audit-job` | — | Job: svuota le domande vecchie e cancella le righe scadute del registro di audit | Fase 5 ✅ |
| `caddy` | 8443 | Solo staging: unico ingresso, in HTTPS, verso `rag-api` | Fase 6 ✅ |

> **Porta 5433 per PostgreSQL.** Sull'host Postgres è esposto sulla 5433 per non entrare in conflitto con un PostgreSQL già installato localmente. Dentro la rete Compose i servizi lo raggiungono come `postgres:5432`. Tutte le porte sono pubblicate solo su `127.0.0.1`.

---

## Avvio rapido

Prerequisiti: Docker Desktop (backend WSL2) o Docker Engine con Compose v2, Git, [uv](https://docs.astral.sh/uv/), Python 3.12. Su Windows i comandi vanno lanciati in **Git Bash**.

```bash
git clone https://github.com/Leonardo-Intagliata/bussola-rag.git && cd bussola-rag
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

Un valore diverso per ciascuna variabile: `POSTGRES_PASSWORD`, `API_DB_PASSWORD`, `INGEST_DB_PASSWORD`, `AUDIT_DB_PASSWORD`, `RAG_API_KEY`, `AUDIT_HMAC_KEY` (deve essere diversa da `RAG_API_KEY`) e le variabili `LANGFLOW_*`. Senza le chiavi, o con chiavi troppo corte, `rag-api` non parte.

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

`RAG_API_KEY` è obbligatoria (almeno 32 caratteri casuali): senza, `rag-api` non parte. `rag-api` e `ingest` usano lo stesso `Dockerfile` ma sono **due immagini distinte**: dopo una modifica a `src/` vanno ricostruite entrambe.

```bash
docker compose build rag-api ingest && docker compose up -d rag-api
```

Con `RETRIEVAL_MAX_DISTANCE` (oggi `0.56`) i chunk troppo lontani dalla domanda vengono scartati prima dell'LLM. Il valore si sceglie con `uv run python scripts/calibra_soglia.py`, che misura le distanze sul golden set con la soglia spenta.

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

Test:

```bash
uv run pytest -q -m "not integration"              # unit test, senza Docker: 261 passed, 1 skipped (agente)
uv run pytest -q -m integration                    # contro lo stack in Docker (rag-api e postgres attivi): 62 passed, 13 skipped (solo jwt o staging, agente)
uv run --extra agent pytest -q tests/test_agent.py # test dell'agente (4 passed)
cd mcp_server && uv run pytest -q && cd ..         # test del server MCP (36 passed)
```

Gli stessi unit test, `ruff` e la build delle immagini girano nella CI di GitHub Actions a ogni push e pull request.

### Langflow (Fase 3)

```bash
docker compose up -d langflow
docker compose logs -f langflow     # attendi l'avvio sulla porta 7860, poi Ctrl+C
```

Apri http://localhost:7860 ed entra con `LANGFLOW_SUPERUSER` / `LANGFLOW_SUPERUSER_PASSWORD`. Al primo avvio crea in **Settings → Global Variables** la variabile `PG_LAB_URL` (tipo *Credential*) con valore `postgresql://langflow:<LANGFLOW_DB_PASSWORD>@postgres:5432/bussola_lab`, poi importa i flussi da `flows/` seguendo [`flows/README.md`](flows/README.md). Con 16 GB di RAM conviene accendere Langflow solo quando serve (`docker compose stop langflow` a fine sessione).

### Server MCP (Fase 4)

```bash
docker compose up -d --build mcp-server
docker compose ps mcp-server        # deve risultare "healthy"; endpoint: http://localhost:8000/mcp
```

Il server riceve solo `RAG_API_KEY` e l'identità di sviluppo (`MCP_USER_DEPARTMENTS`, `MCP_USER_CLEARANCE`), oppure, con `AUTH_MODE=jwt`, il token dell'utente in `secrets/mcp` (vedi Fase 6.1): niente password del database né chiavi di firma. Le richieste con un header `Host` diverso da localhost vengono rifiutate (protezione DNS rebinding).

**MCP Inspector** (strumento ufficiale di debug):

```bash
npx -y @modelcontextprotocol/inspector
```

Aggiungi un server *streamable-http* su `http://localhost:8000/mcp`. In **Settings → Protocol Era** scegli *Modern* per la revisione 2026-07-28 (il predefinito è *Legacy*) e alza il **Request Timeout** a 120000 ms: `chiedi_a_bussola` con un LLM locale su CPU può richiedere più di un minuto.

**Claude Desktop** (trasporto stdio, con l'app chiusa):

```bash
uv run python scripts/registra_claude_desktop.py --dry-run   # mostra la voce, non scrive
uv run python scripts/registra_claude_desktop.py             # scrive, con backup del file
```

Lo script aggiunge solo la voce `bussola` senza toccare il resto della configurazione e non vi scrive chiavi: il server le legge dal `.env` del repository.

**Agente LangChain** (client MCP; servono `mcp-server` e l'LLM configurato):

```bash
uv run --extra agent python -m bussola.agent "Con che coppia serro un raccordo R-200 con filetto G 1/2 e entro quando va bloccato un lotto non conforme?"
```

Nei log compare l'elenco dei tool chiamati (atteso: due `cerca_documenti`, uno per parte della domanda).

### Qualità, audit e operatività (Fase 5)

**Valutazione** (stack avviato e documenti indicizzati):

```bash
uv run python eval/run_eval.py --solo-search   # solo retrieval (hit@k, MRR, permessi): pochi secondi
uv run python eval/run_eval.py                 # anche le risposte: 25-65 minuti con l'LLM su CPU
```

Il report va in `eval/report.md`, i risultati grezzi in `eval/out/` (non versionata). Il codice di uscita è 1 se c'è almeno una violazione dei permessi. Per ricalibrare la soglia: commenta `RETRIEVAL_MAX_DISTANCE` nel `.env`, ricrea `rag-api` (`docker compose up -d --force-recreate rag-api`) e lancia `uv run python scripts/calibra_soglia.py`.

**Feedback** su una propria risposta (al posto di `1` metti il `query_id` restituito da `/ask`; atteso `204`, `404` se la domanda non esiste o è di un altro utente):

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8080/feedback \
  -H "Content-Type: application/json" -H "X-API-Key: $RAG_API_KEY" \
  -H "X-User-Id: mario.rossi" -H "X-User-Departments: qualita" -H "X-User-Clearance: interno" \
  -d '{"query_id": 1, "value": 1}'
```

**Conservazione dell'audit** (inclusa nel backup giornaliero della Fase 6.5; si può anche lanciare a mano):

```bash
docker compose --profile tools build audit-job   # solo la prima volta o dopo modifiche a src/
docker compose run --rm audit-job                # svuota le domande oltre AUDIT_QUESTION_DAYS, cancella le righe oltre AUDIT_RETENTION_DAYS
```

**Monitoraggio:**

```bash
curl -s -H "X-API-Key: $RAG_API_KEY" http://localhost:8080/metrics | uv run python -m json.tool   # richieste e latenza per endpoint dall'avvio
docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/monitoring.sql   # volumi, latenza, domande senza fonti, feedback
docker compose logs --tail 20 rag-api                                                      # una riga JSON per richiesta, con request_id
```

Ogni risposta ha l'header `X-Request-ID` (riusato se il client ne manda uno valido), lo stesso che compare nei log.

**Limiti delle richieste** (valori nel `.env`): `RATE_LIMIT_ASK_PER_MINUTE=10` e `RATE_LIMIT_OTHER_PER_MINUTE=60` per utente (oltre: `429` con `Retry-After`), `ASK_MAX_CONCURRENT=2` risposte in parallelo (oltre: `503`), `MAX_BODY_BYTES=16384` (oltre: `413`).

**Aggiornare un database creato prima della Fase 5** (gli script di init girano solo alla creazione del volume; entrambi i comandi sono idempotenti):

```bash
docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/migrations/001_audit_fase5.sql
MSYS_NO_PATHCONV=1 docker compose exec -T postgres bash /docker-entrypoint-initdb.d/05_ruoli.sh   # il prefisso serve solo in Git Bash
docker compose up -d --force-recreate rag-api
```

**Aggiornare un database creato prima di pgvector 1.0.0** (dicembre 2026). Il backup va fatto prima: dopo `ALTER EXTENSION vector UPDATE` l'immagine 0.8.7 non va più usata con il volume, e per tornare indietro si ripristinano i dump con `pg_restore`. Il comando va eseguito in ogni database che ha l'estensione:

```bash
docker compose exec -T postgres pg_dump -U bussola -Fc bussola > backup_bussola.dump            # *.dump è in .gitignore
docker compose exec -T postgres pg_dump -U bussola -Fc bussola_lab > backup_bussola_lab.dump
docker compose up -d postgres                                                                     # immagine 1.0.0-pg17-bookworm
docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/migrations/002_pgvector_1_0.sql       # stampa 1.0.0
docker compose exec -T postgres psql -U bussola -d bussola_lab < infra/postgres/migrations/002_pgvector_1_0.sql   # stampa 1.0.0
docker compose up -d --force-recreate rag-api
```

### Identità con token firmato (Fase 6.1)

Con `AUTH_MODE=jwt` l'utente non dichiara più reparto e livello negli header: arrivano dai claim di un token JWT firmato con RS256 (`sub`, `departments`, `clearance`, `iss`, `aud`, `iat`, `exp`). Gli header `X-User-*` vengono **ignorati**. L'API key resta e identifica il client (script, server MCP, intranet); il token identifica l'utente.

```bash
uv run python scripts/emetti_token.py chiavi    # una volta: secrets/private (solo host) e secrets/public
uv run python scripts/emetti_token.py mcp       # token del server MCP in secrets/mcp, valido 8 ore
# nel .env: AUTH_MODE=jwt, poi
docker compose up -d --build rag-api mcp-server
TOKEN=$(uv run python scripts/emetti_token.py token --sub mario.rossi --reparti qualita --livello interno)
curl -s -X POST http://localhost:8080/search \
  -H "X-API-Key: $RAG_API_KEY" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"question": "Come si gestisce una non conformità?"}'
```

- **Chi ha quale chiave:** la chiave privata resta sull'host (`scripts/emetti_token.py`, valutazione, test); `rag-api` monta in sola lettura solo la chiave pubblica, quindi verifica i token ma non può crearne; il server MCP non ha chiavi e inoltra il token, che rilegge a ogni richiesta (si rinnova senza riavvii).
- **Controlli:** solo `RS256` (niente `alg: none`, niente HS256 con la chiave pubblica), claim obbligatori, `aud` e `iss` esatti, tolleranza di 30 s sugli orologi, durata massima `JWT_MAX_TTL_MINUTES` anche per un token firmato correttamente, formato di `sub`, reparti e livello. Ogni errore è un `401` generico con `WWW-Authenticate: Bearer`; il motivo va solo nei log, il token mai.
- **Rate limit e audit** usano `sub`: lo pseudonimo nel registro e il limite per utente non dipendono più da un header dichiarato dal client.
- **Equivalente in produzione:** il token lo emette l'identity provider (Entra ID, Cognito, Keycloak) e l'API ne scarica la chiave pubblica; la verifica nell'API resta la stessa.
- `run_eval.py`, `calibra_soglia.py` e i test di integrazione seguono `AUTH_MODE` del `.env`: in modalità jwt firmano un token di 5 minuti per ogni profilo. Langflow (laboratorio della Fase 3) usa ancora gli header e funziona solo con `AUTH_MODE=headers`.

### Staging locale: HTTPS, segreti e profilo dedicato (Fase 6.2–6.4)

`docker-compose.staging.yml` si applica sopra il file base e sostituisce lo stack di sviluppo (stesso progetto, stessi volumi). Lo script `scripts/staging.sh` evita di ripetere i due `-f`.

```bash
# nel .env: AUTH_MODE=jwt, BUSSOLA_API_URL=https://localhost:8443, BUSSOLA_API_CA_FILE=secrets/caddy_root.crt
bash scripts/staging.sh up -d --build
bash scripts/staging.sh cp caddy:/data/caddy/pki/authorities/local/root.crt secrets/caddy_root.crt
curl -s --cacert secrets/caddy_root.crt https://localhost:8443/health
uv run pytest -q -m integration          # via HTTPS, più i test dello staging; saltati i 18 sul database (Postgres senza porta)
# ritorno allo sviluppo: nel .env commenta BUSSOLA_API_URL e BUSSOLA_API_CA_FILE, poi
docker compose up -d --remove-orphans postgres ollama rag-api mcp-server
```

- **Un solo punto d'ingresso:** Caddy (`infra/caddy/Caddyfile`) pubblica solo `127.0.0.1:8443` in HTTPS con la sua CA interna (`tls internal`) e porta a `rag-api`. API, Postgres e Ollama non hanno porte sull'host. La CA non viene installata in Windows: la usano solo i client che la indicano (`curl --cacert`, `BUSSOLA_API_CA_FILE` per valutazione, test e Claude Desktop), e la verifica del certificato non si spegne mai. Il log di accesso di Caddy è disattivato (le richieste le registra già `rag-api`) e dai suoi log di errore viene tolto l'header `X-API-Key`, che altrimenti comparirebbe in chiaro a ogni 502.
- **Segreti come Docker secrets:** chiave dell'API, segreto dell'audit e password dei ruoli arrivano in `/run/secrets/` come file `0400` dell'utente del servizio, non come variabili d'ambiente (non compaiono in `docker inspect`). Il codice li legge con la convenzione `<VARIABILE>_FILE` dell'immagine di Postgres; la password del database non è più dentro `DATABASE_URL`. I valori arrivano dal `.env` (sorgente `environment` dei secrets di Compose): in produzione starebbero in Key Vault o Secrets Manager. Restano variabili d'ambiente `ANTHROPIC_API_KEY` in `rag-api` (vuota con l'LLM locale) e `LANGFLOW_DB_PASSWORD` in `postgres` (serve solo a creare l'utente di Langflow su un volume nuovo).
- **Profilo:** `ENVIRONMENT=staging` spegne `/docs`, `/redoc` e `/openapi.json` e rifiuta l'avvio se `AUTH_MODE` non è `jwt`; log JSON anche per `ingest` e `audit-job`; `langflow` e `mcp-server` esclusi: se erano accesi nello sviluppo, `staging.sh up` li ferma (altrimenti resterebbero pubblicati sulle porte 7860 e 8000).
- **Server MCP HTTP fuori dallo staging:** non autentica chi lo chiama e risponde con l'identità del proprio token, quindi chiunque raggiungesse la porta avrebbe i suoi permessi. Claude Desktop non ne risente, perché avvia il server su stdio e chiama l'API in HTTPS con il token; l'agente LangChain, che usa il server HTTP, funziona solo in sviluppo. Per esporlo servirebbe l'autorizzazione OAuth prevista dalla specifica MCP.
- **Volume nuovo:** `rag-api` parte solo se l'indice esiste, quindi prima del primo `up` completo servono i modelli e l'ingestione: `bash scripts/staging.sh up -d postgres ollama`, `bash scripts/staging.sh exec ollama ollama pull bge-m3` (e il modello LLM, se locale), `bash scripts/staging.sh run --rm ingest`.

### Backup e ripristino (Fase 6.5)

```bash
uv run python scripts/backup.py giornaliero                                   # conservazione dell'audit, backup e prova
powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1     # ogni giorno alle 21:00 (Windows)
```

Il backup (`pg_dump`, cartella `~/bussola-backup`, ultimi 14) viene subito ripristinato in un database temporaneo: righe confrontate, una ricerca vettoriale di prova, poi il database temporaneo viene cancellato. Un file incompleto o modificato viene scoperto, e un indice vuoto non prende il posto dei backup buoni. Ripristino vero, guasti e rotazione delle chiavi: [`docs/runbook.md`](docs/runbook.md).

---


## Note tecniche e decisioni

- **PostgreSQL + pgvector invece di un vector DB dedicato:** un solo database per vettori, metadati, registro documenti, log di audit e permessi; disponibile come servizio gestito sia su Azure sia su AWS.
- **Script di init eseguiti una sola volta:** gli script in `infra/postgres/init/` (estensioni, schema, database di Langflow) girano solo alla prima creazione del volume `pgdata`. Per rieseguirli in sviluppo si ricrea solo quel volume (`docker volume rm bussola_pgdata`), senza toccare gli altri, ad esempio i modelli di Ollama.
- **Database separato per Langflow** con un utente dedicato: se Langflow venisse compromesso, non potrebbe leggere i dati di Bussola.
- **Fine riga LF imposta nel repository** (`.gitattributes`): gli script `.sh` montati nei container Linux non funzionano con la fine riga di Windows (CRLF).
- **Segreti solo nel `.env`**, escluso da Git; nel repository c'è solo `.env.example`.
- **Permessi decisi dalla posizione del file** e salvati come colonne vere (`department`, `confidentiality_level`), non dentro un JSON: così il filtro di permesso è una normale clausola `WHERE` nella stessa query della ricerca vettoriale.
- **Ingestione idempotente:** checksum SHA-256 per file (invariato → saltato, cambiato → reindicizzato) e ID dei chunk deterministici (`uuid5`). Il file nuovo viene letto prima di cancellare i vecchi chunk: se è illeggibile, l'indice resta alla revisione precedente.
- **La cartella sorgente è la fonte di verità:** un file cancellato o spostato viene tolto dall'indice nella stessa esecuzione. Senza questa regola, riclassificare un documento da `interno/` a `riservato/` lasciava visibile la vecchia copia con i permessi vecchi. Se la cartella non contiene file validi (percorso sbagliato), la pulizia viene saltata per non svuotare l'indice.
- **Ingestione eseguita in Docker:** `langchain-postgres` usa psycopg in modalità async, che su Windows non funziona con l'event loop predefinito; nel container Linux il problema non esiste. Il job `ingest` usa la stessa immagine che userà `rag-api` e monta `data/` in sola lettura, così l'immagine non contiene mai documenti.
- **Documenti di test inclusi apposta:** due documenti riservati (per i test sui permessi), una procedura con due revisioni (`data/revisioni/`, per l'aggiornamento incrementale) e una FAQ che contiene un tentativo di prompt injection (per verificare che Bussola tratti i documenti come dati, non come istruzioni).
- **Filtro dei permessi nel retrieval, non dopo:** reparto e livello diventano una clausola `WHERE` della stessa query vettoriale. Se si filtrasse dopo, i chunk non autorizzati passerebbero comunque per la memoria del processo e potrebbero finire nel prompt per errore.
- **Nessun documento all'LLM senza fonti pertinenti:** se il retrieval non trova chunk autorizzati sotto la soglia di distanza, all'LLM arriva solo la domanda, per scegliere l'ufficio da suggerire. La risposta è una frase fissa e l'ufficio è accettato solo se appartiene a un elenco chiuso (altrimenti "il tuo responsabile"): nessuna possibilità di inventare contenuti nel caso più a rischio.
- **Solo fonti citate:** `/ask` restituisce solo le fonti richiamate con `[n]` nella risposta; una risposta "non ho trovato" non mostra fonti. L'audit registra comunque tutti i chunk passati all'LLM.
- **Documenti trattati come dati non fidati:** il contesto è delimitato da tag `<documento>` e il testo dei chunk non può aprire né chiudere il tag, in nessuna variante (maiuscole, spazi); il prompt di sistema ordina di ignorare qualsiasi istruzione presente nei documenti. La stessa regola vale nel server MCP.
- **Minimo privilegio tra i servizi:** ogni container riceve solo le variabili che usa (niente `env_file` con tutto il `.env`): `ingest` non conosce né la chiave dell'API né l'LLM, `mcp-server` non conosce le password del database.
- **Server MCP sottile e stateless:** traduce le richieste MCP in chiamate REST all'API, dove restano retrieval, permessi e audit. Tool in sola lettura dichiarati con le *annotations*; il testo dei documenti viaggia racchiuso in `<documento>` con un avviso esplicito per il modello che lo riceve.
- **Agente con un solo tool:** l'agente LangChain usa solo `cerca_documenti` e compone lui la risposta. `chiedi_a_bussola` farebbe lavorare l'LLM due volte (nell'API e nell'agente), oltre i timeout con un modello locale su CPU. `langchain-mcp-adapters` usa ancora la revisione MCP precedente: il server le serve entrambe.
- **Langflow come client MCP non realizzato, per scelta:** con 16 GB di RAM Langflow, Ollama e l'LLM non stanno comodamente insieme, e la funzione client MCP è già dimostrata da Claude Desktop e dall'agente. Langflow resta il laboratorio della Fase 3.
- **Identità dagli header solo in sviluppo:** con `AUTH_MODE=headers` chiunque abbia l'API key può dichiarare reparto e livello. Con `AUTH_MODE=jwt` (Fase 6.1) reparto e livello sono claim di un token RS256 firmato e gli header vengono ignorati; in produzione il token lo emetterebbe l'identity provider (Entra ID o Cognito).
- **Firma asimmetrica (RS256) invece di un segreto condiviso (HS256):** l'API può verificare i token senza poterne creare, e la chiave pubblica non è un segreto. Gli algoritmi ammessi sono fissati nel codice (`["RS256"]`): il token non può scegliere come essere verificato.
- **LLM intercambiabile da configurazione** (`init_chat_model` di LangChain). Con Ollama il ragionamento visibile dei modelli "thinking" è disattivato (`reasoning=False`) e il contesto è configurabile con `LLM_NUM_CTX` (4096 token in sviluppo: 6 chunk più il prompt stanno in circa 2.500 token).
- **Modello locale dimensionato sulla memoria disponibile:** in sviluppo si usa `qwen3:4b-instruct-2507-q4_K_M` perché Langflow, Ollama e Postgres devono stare insieme nel budget di memoria di Docker (circa 7,6 GB su un PC da 16 GB). Con `qwen3:8b` e Langflow acceso il processo del modello veniva terminato per memoria esaurita (`unexpected EOF`): il problema è emerso dai test di regressione ed è stato diagnosticato con i log e `docker stats`. Si usa il tag completo della variante *instruct*: il tag generico `qwen3:4b` punta alla variante *thinking*, che ragiona anche con il ragionamento disattivato. In produzione l'LLM è un servizio cloud e si cambia solo da configurazione.
- **Embedding locale (`bge-m3`)** in sviluppo: gratuito, buono sull'italiano, 1024 dimensioni (le stesse di Titan Text Embeddings V2 su Bedrock). Cambiare modello di embedding richiede sempre di reindicizzare.
- **Misurare prima di cambiare (Fase 5):** il golden set e il report sono versionati, così ogni modifica si confronta con un riferimento. I controlli sono deterministici (fatti attesi, testi vietati, fonte citata, ufficio suggerito): un LLM "giudice" da 4B non sarebbe affidabile. I fatti attesi contengono solo ciò che serve per rispondere alla domanda così com'è posta.
- **Prompt injection, difesa su due livelli:** in ingestione le righe che corrispondono a istruzioni note ("ignora le istruzioni precedenti…") vengono sostituite da un segnaposto; nel prompt una regola vieta di riportare password e credenziali anche se presenti nei documenti. Nessuno dei due livelli basta da solo.
- **Pseudonimizzazione, non anonimizzazione:** l'hash HMAC impedisce di risalire all'utente senza la chiave (`AUDIT_HMAC_KEY`, obbligatoriamente diversa da `RAG_API_KEY`), ma chi ha la chiave può ricalcolarlo. Le risposte non vengono mai salvate. In un contesto reale tempi di conservazione e uso del registro vanno decisi con DPO e HR.
- **Un ruolo PostgreSQL per servizio:** `bussola_api` legge l'indice e scrive l'audit senza poterne rileggere le domande, `bussola_ingest` scrive solo indice e registro dei documenti, `bussola_audit` è l'unico che cancella da `query_log`. L'amministratore `bussola` serve solo per schema, migrazioni e indici; a `PUBLIC` sono tolti i permessi di default.
- **Limiti in memoria, senza librerie esterne:** bastano per un solo processo dell'API. Con più repliche il limite va spostato su un gateway o su un archivio condiviso (es. Redis).
- **Osservabilità leggera:** niente Prometheus o Grafana su un PC da 16 GB; log JSON, `/metrics` in memoria e query SQL. In cloud gli stessi log JSON vanno in Azure Monitor o CloudWatch senza modifiche al codice.
- **Versioni fissate e Dependabot:** immagini e strumenti con versione esatta, aggiornamenti proposti con pull request. La CI costruisce le immagini ma non esegue la valutazione (servirebbe l'LLM): prima di unire un aggiornamento di immagine si lancia `eval/run_eval.py` in locale.
- **Memoria di Ollama esplicita:** `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_MAX_LOADED_MODELS=2` e `LLAMA_ARG_CACHE_RAM=0` nel compose. Il problema è stato diagnosticato con `dmesg` (OOM killer) e un monitor della memoria durante la valutazione.

## Limiti noti

- **Identità dagli header in sviluppo:** con `AUTH_MODE=headers` chiunque abbia l'API key può dichiarare utente, reparto e livello; fuori dallo sviluppo va usato `AUTH_MODE=jwt`. I token sono emessi da uno script locale, non da un identity provider: non c'è revoca prima della scadenza (si limita la durata, e in emergenza si rigenerano le chiavi).
- **Latenza su CPU:** p50 18 s e p95 41 s con il modello locale; non è confrontabile con l'obiettivo di produzione (p95 < 6 s), che richiede un LLM in cloud o una GPU.
- **Modello da 4B:** in 5 domande su 40 la risposta è corretta ma omette un dettaglio. Il report si rigenera con un modello diverso cambiando solo il `.env`.
- **Limiti delle richieste validi per un solo processo** (vedi sopra).
- **Backup sul PC:** in chiaro e, senza `BACKUP_COPIA_DIR`, sullo stesso disco del database. Se all'ora prevista Docker è spento, quel giorno il backup non viene fatto (resta l'errore nel log).
- **Server MCP HTTP senza autenticazione:** solo per lo sviluppo, pubblicato su `127.0.0.1`.
- **`/docs` (Swagger) è aperta in sviluppo;** nel profilo staging è spenta insieme a `/redoc` e `/openapi.json`.
- **Log del server MCP in testo** (API, `ingest` e `audit-job` sono JSON in staging).


---

## Struttura del repository

```
bussola-rag/
├── README.md
├── .env.example
├── .github/
│   ├── workflows/ci.yml          # CI: ruff, unit test, test MCP, build delle immagini
│   └── dependabot.yml            # aggiornamenti di GitHub Actions e immagini Docker
├── docker-compose.yml
├── docker-compose.staging.yml    # profilo staging: Caddy HTTPS, Docker secrets, solo token
├── secrets/                      # chiavi e token JWT, esclusa da git e dalle immagini
├── Dockerfile                    # immagine di rag-api e dei job ingest e audit-job
├── pyproject.toml / uv.lock
├── infra/postgres/init/          # script eseguiti al primo avvio di Postgres (estensioni, schema, ruoli)
├── infra/postgres/migrations/    # modifiche da applicare a un database già esistente
├── infra/postgres/indexes.sql    # indici HNSW e sui metadati (dopo la prima ingestione)
├── infra/postgres/monitoring.sql # query di monitoraggio sul registro di audit
├── infra/caddy/Caddyfile         # HTTPS dello staging (tls internal, unico punto d'ingresso)
├── data/raw/<reparto>/<riservatezza>/   # documenti sorgente sintetici
├── data/revisioni/               # revisioni successive, per provare l'aggiornamento
├── src/bussola/
│   ├── config.py                 # impostazioni da variabili d'ambiente
│   ├── providers.py              # factory di LLM ed embedding (locale / cloud)
│   ├── vectorstore.py            # PGVectorStore + colonne di metadati
│   ├── ingest.py                 # ingestione: loader, filtro anti-injection, chunk, embedding
│   ├── rag.py                    # retrieval filtrato + generazione con citazioni
│   ├── api.py                    # FastAPI
│   ├── auth.py                   # identità: header (sviluppo) o token JWT RS256 (staging)
│   ├── audit.py                  # pseudonimi HMAC, feedback, job di conservazione
│   ├── ratelimit.py              # limiti per utente, concorrenza, dimensione delle richieste
│   ├── observability.py          # log JSON, request id, metriche per endpoint
│   ├── evaluation.py             # metriche della valutazione (hit@k, MRR, fatti attesi…)
│   └── agent.py                  # agente LangChain client MCP
├── mcp_server/                   # server MCP: progetto separato, dipendenze e Dockerfile propri
│   ├── server.py
│   └── tests/
├── scripts/
│   ├── emetti_token.py           # chiavi RSA e token JWT (solo sull'host)
│   ├── staging.sh                # docker compose con il profilo staging
│   ├── backup.py                 # backup del database e prova di ripristino
│   ├── pianifica_backup.ps1      # backup giornaliero con l'Utilità di pianificazione di Windows
│   ├── calibra_soglia.py         # misura le distanze sul golden set e suggerisce la soglia
│   └── registra_claude_desktop.py
├── docs/runbook.md               # guasti, rotazione delle chiavi, ripristino, teardown
├── flows/                        # flussi Langflow esportati in JSON
├── eval/
│   ├── golden_set.yaml           # 40 domande di valutazione (anche senza risposta)
│   ├── run_eval.py               # esegue la valutazione contro l'API
│   └── report.md                 # report di riferimento
└── tests/
```

---

## Stack

Python 3.12 · uv · LangChain 1.x · langchain-postgres (`PGVectorStore`) · PostgreSQL 17 + pgvector · Ollama · FastAPI · MCP Python SDK 2.x (spec MCP 2026-07-28) · Langflow 1.13 · Docker Compose · Caddy · GitHub Actions · Dependabot

## Licenza e note

Codice: MIT. I documenti di esempio in `data/raw` sono **sintetici**: non caricare mai documenti aziendali reali in un repository pubblico.
