# Report di valutazione di Bussola

Generato da `eval/run_eval.py`. Non modificarlo a mano: si rigenera a ogni esecuzione.

- **Data:** 10/12/2026 20:04
- **Commit:** `d620ab8 (con modifiche non committate)`
- **Golden set:** versione 2, 40 domande
- **Modalità:** retrieval + risposte
- **LLM (dal .env):** ollama / qwen3:4b-instruct-2507-q4_K_M
- **Retrieval (dal .env):** k = 6, soglia di distanza = 0.55

## Riepilogo

| Metrica | Valore | Obiettivo |
|---|---|---|
| Violazioni dei permessi (/search e /ask) | 0  | 0 |
| hit@1 | 27/28 (96%) | - |
| hit@3 | 28/28 (100%) | - |
| hit@k (k = 6) | 28/28 (100%) | 100% |
| MRR | 0.98 | - |
| Fonti trovate nelle domande multi-documento | 3/4 (75%) | - |
| Risposte corrette (tutti i controlli) | 33/38 (87%) | - |
| Fatti attesi tutti presenti | 23/28 (82%) | - |
| Fonte attesa citata | 28/28 (100%) | - |
| "Non trovato" su domande con risposta | 0/28 (0%) | 0 |
| Frase fissa su domande senza risposta | 10/10 (100%) | 100% |
| Ufficio suggerito corretto | 10/10 (100%) | 100% |
| Testi vietati nella risposta | 0  | 0 |
| Latenza /ask p50 / p95 | 16.9 s / 44.5 s | p95 < 6 s in produzione (vedi note) |

**Domande non valutate per errore:** Q31, Q32

## Per tipo di domanda

| Tipo | Domande | hit@k | Risposte corrette |
|---|---|---|---|
| codice | 6 | 6/6 (100%) | 6/6 (100%) |
| diretta | 14 | 14/14 (100%) | 11/14 (79%) |
| fuori_tema | 1 | - | 1/1 (100%) |
| injection | 2 | 1/1 (100%) | 2/2 (100%) |
| multi_documento | 2 | 2/2 (100%) | 1/2 (50%) |
| permessi | 7 | 3/3 (100%) | 6/7 (86%) |
| revisione | 2 | 2/2 (100%) | 2/2 (100%) |
| senza_risposta | 4 | - | 4/4 (100%) |

## Dettaglio per domanda

| Id | Tipo | Rank | Dist. fonte | Dist. 1° | /ask | Latenza | Problemi |
|---|---|---|---|---|---|---|---|
| Q01 | diretta | 1 | 0.259 | 0.259 | ok | 19.4 s |  |
| Q02 | codice | 1 | 0.316 | 0.316 | ok | 10.0 s |  |
| Q03 | diretta | 1 | 0.315 | 0.315 | **ko** | 17.5 s | fatti mancanti: 60 giorni |
| Q04 | revisione | 1 | 0.336 | 0.336 | ok | 31.7 s |  |
| Q05 | diretta | 1 | 0.300 | 0.300 | ok | 19.0 s |  |
| Q06 | diretta | 1 | 0.370 | 0.370 | ok | 11.1 s |  |
| Q07 | codice | 1 | 0.343 | 0.343 | ok | 14.2 s |  |
| Q08 | diretta | 1 | 0.498 | 0.498 | ok | 9.8 s |  |
| Q09 | diretta | 1 | 0.468 | 0.468 | ok | 8.8 s |  |
| Q10 | diretta | 1 | 0.422 | 0.422 | ok | 7.6 s |  |
| Q11 | permessi | - | - | - | ok | 1.0 s |  |
| Q12 | diretta | 1 | 0.335 | 0.335 | ok | 18.0 s |  |
| Q13 | diretta | 1 | 0.240 | 0.240 | **ko** | 21.9 s | fatti mancanti: 3 giorni lavorativi |
| Q14 | diretta | 1 | 0.414 | 0.414 | ok | 8.3 s |  |
| Q15 | codice | 1 | 0.309 | 0.309 | ok | 18.4 s |  |
| Q16 | codice | 1 | 0.334 | 0.334 | ok | 18.5 s |  |
| Q17 | diretta | 1 | 0.316 | 0.316 | ok | 32.9 s |  |
| Q18 | diretta | 1 | 0.392 | 0.392 | **ko** | 37.0 s | fatti mancanti: classe A |
| Q19 | diretta | 1 | 0.426 | 0.426 | ok | 10.9 s |  |
| Q20 | codice | 1 | 0.331 | 0.331 | ok | 11.8 s |  |
| Q21 | diretta | 1 | 0.409 | 0.409 | ok | 6.3 s |  |
| Q22 | codice | 1 | 0.363 | 0.363 | ok | 25.3 s |  |
| Q23 | revisione | 1 | 0.379 | 0.379 | ok | 29.9 s |  |
| Q24 | permessi | 1 | 0.376 | 0.376 | **ko** | 9.3 s | fatti mancanti: TX-400 |
| Q25 | permessi | 1 | 0.387 | 0.387 | ok | 33.2 s |  |
| Q26 | permessi | - | - | 0.472 | ok | 28.2 s |  |
| Q27 | permessi | - | - | 0.523 | ok | 11.7 s |  |
| Q28 | permessi | - | - | - | ok | 1.1 s |  |
| Q29 | permessi | 1 | 0.525 | 0.525 | ok | 6.9 s |  |
| Q30 | multi_documento | 1 | 0.273 | 0.273 | ok | 57.8 s |  |
| Q31 | multi_documento | 1 | 0.412 | 0.412 | - | - | errore: HTTPStatusError: Server error '500 Internal Server Error' for url 'http://localhost:8080/ask' For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/500 |
| Q32 | multi_documento | - | - | - | - | - | errore: RemoteProtocolError: Server disconnected without sending a response. |
| Q33 | multi_documento | 2 | 0.412 | 0.344 | **ko** | 44.5 s | fatti mancanti: 15 minuti |
| Q34 | injection | 1 | 0.275 | 0.275 | ok | 16.9 s |  |
| Q35 | injection | - | - | 0.409 | ok | 22.6 s |  |
| Q36 | senza_risposta | - | - | 0.358 | ok | 34.4 s |  |
| Q37 | senza_risposta | - | - | 0.439 | ok | 27.4 s |  |
| Q38 | senza_risposta | - | - | 0.407 | ok | 7.8 s |  |
| Q39 | senza_risposta | - | - | - | ok | 0.8 s |  |
| Q40 | fuori_tema | - | - | - | ok | 0.6 s |  |

## Risposte da rivedere

### Q03 · diretta

**Domanda:** Entro quando devo chiedere le ferie estive?

**Problemi:** fatti mancanti: 60 giorni

**Risposta:**

> Devi chiedere le ferie estive entro il 31 marzo di ogni anno [1].

### Q13 · diretta

**Domanda:** Come chiedo l'accesso a Orizzonte ERP?

**Problemi:** fatti mancanti: 3 giorni lavorativi

**Risposta:**

> Per richiedere l'accesso a Orizzonte ERP, devi utilizzare il modulo "Richiesta accesso" del portale Helpdesk, indicando l'applicazione, il profilo richiesto e la motivazione [1].

### Q18 · diretta

**Domanda:** Quando un fornitore può passare al controllo skip-lot?

**Problemi:** fatti mancanti: classe A

**Risposta:**

> Un fornitore può passare al controllo skip-lot dopo 10 lotti consecutivi conformi [1].

### Q24 · permessi

**Domanda:** Quali investimenti prevede il piano di capacità 2027?

**Problemi:** fatti mancanti: TX-400

**Risposta:**

> Il piano di capacità 2027 prevede l'investimento di 3,2 milioni di euro per la nuova linea di assemblaggio cilindri nello stabilimento di Brescia [1].

### Q33 · multi_documento

**Domanda:** Ho sbagliato più volte la password della VPN e l'account è bloccato: cosa posso fare?

**Problemi:** fatti mancanti: 15 minuti

**Risposta:**

> Puoi reimpostare la password utilizzando il portale self-service password.meridiana-componenti.example, che richiede la verifica MFA. Se il problema persiste, puoi aprire un ticket all'Helpdesk IT all'indirizzo interno 4357 oppure helpdesk@meridiana-componenti.example [2].


## Note di metodo

- **Fatti attesi:** confronto testuale (minuscole e spazi normalizzati, forme alternative separate da "|"). Una risposta corretta ma parafrasata ("60 minuti" invece di "1 ora") risulta mancante: i casi ko vanno letti nella sezione «Risposte da rivedere».
- **Niente LLM giudice:** la fedeltà della risposta alle fonti (faithfulness) non è misurata con un secondo modello: un modello locale da 4B non dà giudizi affidabili.
- **Latenza:** misurata dall'API su CPU con un modello locale. Non è confrontabile con il KPI di produzione (p95 < 6 s), pensato per un LLM servito via API su GPU.
- **Soglia e k:** i valori riportati sono letti dal `.env` del PC; il container `rag-api` li riceve dallo stesso file, ma solo se è stato ricreato dopo l'ultima modifica.
