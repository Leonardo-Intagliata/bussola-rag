-- infra/postgres/monitoring.sql
-- Query di monitoraggio su query_log (Fase 5.7). Si eseguono come amministratore:
--   docker compose exec -T postgres psql -U bussola -d bussola < infra/postgres/monitoring.sql
-- Nessuna mostra gli pseudonimi degli utenti; solo la 5 mostra il testo delle domande, che
-- dopo AUDIT_QUESTION_DAYS giorni viene svuotato dal job di conservazione.
-- Le richieste di eval/run_eval.py e dei test finiscono anche qui: tenerne conto nei numeri.

\echo '1. Richieste per giorno, endpoint e canale (ultimi 7 giorni)'
SELECT created_at::date AS giorno, endpoint, channel, count(*) AS richieste
FROM query_log
WHERE created_at > now() - interval '7 days'
GROUP BY 1, 2, 3
ORDER BY 1 DESC, 2, 3;

\echo '2. Latenza di /ask per giorno (ms): p50 e p95'
SELECT created_at::date AS giorno,
       count(*) AS domande,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms)) AS p50_ms,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)) AS p95_ms
FROM query_log
WHERE endpoint = 'ask' AND created_at > now() - interval '7 days'
GROUP BY 1
ORDER BY 1 DESC;

\echo '3. Domande a /ask senza documenti recuperati (sopra la soglia: risposta fissa, niente LLM)'
SELECT created_at::date AS giorno,
       count(*) FILTER (WHERE cardinality(source_ids) = 0) AS senza_fonti,
       count(*) AS totale,
       round(100.0 * count(*) FILTER (WHERE cardinality(source_ids) = 0) / count(*), 1)
           AS percentuale
FROM query_log
WHERE endpoint = 'ask' AND created_at > now() - interval '7 days'
GROUP BY 1
ORDER BY 1 DESC;

\echo '4. Feedback sulle risposte (ultimi 30 giorni)'
SELECT count(*) FILTER (WHERE feedback = 1) AS utili,
       count(*) FILTER (WHERE feedback = -1) AS non_utili,
       count(*) FILTER (WHERE feedback IS NULL) AS senza_voto
FROM query_log
WHERE endpoint = 'ask' AND created_at > now() - interval '30 days';

\echo '5. Domande con feedback negativo: dove migliorare documenti o prompt'
SELECT created_at::date AS giorno, left(question, 80) AS domanda,
       cardinality(source_ids) AS n_fonti
FROM query_log
WHERE feedback = -1 AND question <> ''
ORDER BY created_at DESC
LIMIT 20;

\echo '6. Documenti recuperati più spesso (ultimi 30 giorni)'
SELECT fonte, count(*) AS volte
FROM query_log, unnest(source_ids) AS fonte
WHERE created_at > now() - interval '30 days'
GROUP BY fonte
ORDER BY volte DESC
LIMIT 10;
