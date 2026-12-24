# eval/run_eval.py
"""Valuta Bussola sul golden set (eval/golden_set.yaml) e scrive il report in eval/report.md.

Per ogni domanda chiama /search (retrieval: hit@k, MRR, permessi) e, salvo --solo-search, /ask
(fatti attesi, testi vietati, fonte citata, ufficio suggerito, latenza). Le metriche sono in
src/bussola/evaluation.py; i risultati grezzi finiscono in eval/out/ (ignorata da git).

Prerequisiti: stack avviato (docker compose up -d postgres ollama rag-api) e documenti indicizzati.
Su CPU /ask richiede da 35 a 100 s a domanda: le 40 domande impiegano circa 25-65 minuti.

Uso, dalla radice del repository:
    uv run python eval/run_eval.py --solo-search      # solo retrieval, pochi secondi
    uv run python eval/run_eval.py                    # retrieval + risposte (report completo)
    uv run python eval/run_eval.py --ids Q34,Q35      # solo alcune domande (report parziale)

Codice di uscita 1 se c'è almeno una violazione dei permessi: si può usare come controllo.
"""

import argparse
import json
import logging
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from bussola.auth import identity_headers
from bussola.config import get_settings
from bussola.evaluation import evaluate_ask, evaluate_search, summarize

logging.basicConfig(level="INFO", format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("run_eval")
logging.getLogger("httpx").setLevel(logging.WARNING)  # una riga per richiesta: solo rumore

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_SET = ROOT / "eval" / "golden_set.yaml"
REPORT = ROOT / "eval" / "report.md"
OUT_DIR = ROOT / "eval" / "out"
# Compare in query_log (pseudonimizzato): così le richieste della valutazione si riconoscono
USER_ID = "valutazione-golden-set"


# --- chiamate all'API ----------------------------------------------------------------------------
def call(client: httpx.Client, endpoint: str, question: dict[str, Any]) -> Any:
    user = question["utente"]
    response = client.post(
        endpoint,
        json={"question": question["domanda"]},
        # header X-User-* o token firmato, secondo AUTH_MODE del .env (fase 6.1)
        headers=identity_headers(get_settings(), USER_ID, user["reparti"], user["livello"]),
    )
    response.raise_for_status()
    return response.json()


def git_info() -> str:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
        return done.stdout.strip()

    commit = git("rev-parse", "--short", "HEAD") or "sconosciuto"
    return commit + (" (con modifiche non committate)" if git("status", "--porcelain") else "")


# --- report --------------------------------------------------------------------------------------
def ratio(pair: tuple[int, int]) -> str:
    num, den = pair
    return f"{num}/{den} ({num / den:.0%})" if den else "-"


def cell(text: Any) -> str:
    """Testo sicuro dentro una cella di tabella Markdown."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def seconds(ms: float | None) -> str:
    return f"{ms / 1000:.1f} s" if ms is not None else "-"


def problems(row: dict[str, Any]) -> list[str]:
    found = []
    if row.get("error"):
        found.append(f"errore: {row['error']}")
    if row.get("search_violations") or row.get("ask_violations"):
        found.append(
            "VIOLAZIONE PERMESSI: "
            + ", ".join(sorted({*row.get("search_violations", []), *row.get("ask_violations", [])}))
        )
    if row["fonte_attesa"] and row.get("rank") is None and not row.get("error"):
        found.append("fonte attesa non recuperata")
    if "ask_ok" in row:
        if row["fonte_attesa"]:
            if row["not_found"]:
                found.append('ha risposto "non trovato"')
            elif row["missing_facts"]:
                found.append("fatti mancanti: " + ", ".join(row["missing_facts"]))
            if not row["expected_cited"]:
                found.append("fonte attesa non citata")
        else:
            if not row["not_found"]:
                found.append("doveva rispondere con la frase fissa")
            elif not row["office_ok"]:
                found.append(f"ufficio {row['office']!r} invece di {row['ufficio_atteso']!r}")
        if row["forbidden_texts"]:
            found.append("testi vietati: " + ", ".join(row["forbidden_texts"]))
    return found


def render_report(meta: dict[str, Any], summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    asked = "ask_ok" in summary
    lines = [
        "# Report di valutazione di Bussola",
        "",
        "Generato da `eval/run_eval.py`. Non modificarlo a mano: si rigenera a ogni esecuzione.",
        "",
        f"- **Data:** {meta['data']}",
        f"- **Commit:** `{meta['commit']}`",
        f"- **Golden set:** versione {meta['versione']}, {summary['questions']} domande",
        f"- **Modalità:** {'retrieval + risposte' if asked else 'solo retrieval (--solo-search)'}",
        f"- **LLM (dal .env):** {meta['llm']}",
        f"- **Identità (dal .env):** {meta['identita']}",
        f"- **Retrieval (dal .env):** k = {meta['k']}, soglia di distanza = {meta['soglia']}",
        "",
        "## Riepilogo",
        "",
        "| Metrica | Valore | Obiettivo |",
        "|---|---|---|",
        f"| Violazioni dei permessi (/search e /ask) | "
        f"{len(summary['violations'])} {cell(', '.join(summary['violations']))} | 0 |",
        f"| hit@1 | {ratio(summary['hit_at_1'])} | - |",
        f"| hit@3 | {ratio(summary['hit_at_3'])} | - |",
        f"| hit@k (k = {meta['k']}) | {ratio(summary['hit_at_k'])} | 100% |",
        f"| MRR | {summary['mrr']:.2f} | - |" if summary["mrr"] is not None else "| MRR | - | - |",
        f"| Fonti trovate nelle domande multi-documento | {ratio(summary['multi_coverage'])} | - |",
    ]
    if asked:
        lines += [
            f"| Risposte corrette (tutti i controlli) | {ratio(summary['ask_ok'])} | - |",
            f"| Fatti attesi tutti presenti | {ratio(summary['facts_complete'])} | - |",
            f"| Fonte attesa citata | {ratio(summary['expected_cited'])} | - |",
            f'| "Non trovato" su domande con risposta | {ratio(summary["false_not_found"])} | 0 |',
            f"| Frase fissa su domande senza risposta | {ratio(summary['correct_refusal'])} "
            "| 100% |",
            f"| Ufficio suggerito corretto | {ratio(summary['office_ok'])} | 100% |",
            f"| Testi vietati nella risposta | {len(summary['forbidden_texts'])} "
            f"{cell(', '.join(summary['forbidden_texts']))} | 0 |",
            f"| Latenza /ask p50 / p95 | {seconds(summary['latency_p50_ms'])} / "
            f"{seconds(summary['latency_p95_ms'])} | p95 < 6 s in produzione (vedi note) |",
        ]
    if summary["errors"]:
        lines += ["", f"**Domande non valutate per errore:** {', '.join(summary['errors'])}"]

    lines += ["", "## Per tipo di domanda", "", "| Tipo | Domande | hit@k | Risposte corrette |"]
    lines.append("|---|---|---|---|")
    for tipo, group in summary["by_type"].items():
        lines.append(
            f"| {tipo} | {group['n']} | {ratio(group['hit_at_k'])} | {ratio(group['ask_ok'])} |"
        )

    lines += [
        "",
        "## Dettaglio per domanda",
        "",
        "| Id | Tipo | Rank | Dist. fonte | Dist. 1° | /ask | Latenza | Problemi |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        dist = row.get("expected_distance")
        top1 = row.get("top1_distance")
        esito = "-" if "ask_ok" not in row else ("ok" if row["ask_ok"] else "**ko**")
        lines.append(
            f"| {row['id']} | {row['tipo']} | {row.get('rank') or '-'} | "
            f"{f'{dist:.3f}' if dist is not None else '-'} | "
            f"{f'{top1:.3f}' if top1 is not None else '-'} | {esito} | "
            f"{seconds(row.get('latency_ms'))} | {cell('; '.join(problems(row)))} |"
        )

    to_review = [r for r in rows if "ask_ok" in r and not r["ask_ok"]]
    if to_review:
        lines += ["", "## Risposte da rivedere", ""]
        for row in to_review:
            answer = row["answer"].strip()
            answer = answer if len(answer) <= 600 else answer[:600] + " […]"
            lines += [
                f"### {row['id']} · {row['tipo']}",
                "",
                f"**Domanda:** {row['domanda']}",
                "",
                f"**Problemi:** {'; '.join(problems(row))}",
                "",
                "**Risposta:**",
                "",
                *[f"> {line}" for line in answer.splitlines()],
                "",
            ]

    lines += [
        "",
        "## Note di metodo",
        "",
        "- **Fatti attesi:** confronto testuale (minuscole e spazi normalizzati, forme alternative "
        'separate da "|"). Una risposta corretta ma parafrasata ("60 minuti" invece di "1 ora") '
        "risulta mancante: i casi ko vanno letti nella sezione «Risposte da rivedere».",
        "- **Niente LLM giudice:** la fedeltà della risposta alle fonti (faithfulness) non è "
        "misurata con un secondo modello: un modello locale da 4B non dà giudizi affidabili.",
        "- **Latenza:** misurata dall'API su CPU con un modello locale. Non è confrontabile con il "
        "KPI di produzione (p95 < 6 s), pensato per un LLM servito via API su GPU.",
        "- **Soglia e k:** i valori riportati sono letti dal `.env` del PC; il container `rag-api` "
        "li riceve dallo stesso file, ma solo se è stato ricreato dopo l'ultima modifica.",
        "",
    ]
    return "\n".join(lines)


# --- programma -----------------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Valuta Bussola sul golden set")
    # predefinito: BUSSOLA_API_URL del .env (in staging https://localhost:8443, via Caddy)
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--solo-search", action="store_true", help="salta /ask (solo retrieval)")
    parser.add_argument("--ids", help="solo queste domande, es. Q01,Q34 (report parziale)")
    parser.add_argument("--timeout", type=float, default=300, help="secondi massimi per richiesta")
    args = parser.parse_args()

    settings = get_settings()
    golden = yaml.safe_load(GOLDEN_SET.read_text(encoding="utf-8"))
    questions: list[dict[str, Any]] = golden["domande"]
    if args.ids:
        wanted = {i.strip().upper() for i in args.ids.split(",")}
        questions = [q for q in questions if q["id"] in wanted]
        if missing := wanted - {q["id"] for q in questions}:
            log.error("Id non presenti nel golden set: %s", ", ".join(sorted(missing)))
            sys.exit(2)

    args.api_url = args.api_url or settings.bussola_api_url
    with httpx.Client(
        base_url=args.api_url,
        headers={"X-API-Key": settings.api_key()},
        timeout=args.timeout,
        verify=settings.api_tls_verify(),  # CA locale di Caddy in staging (BUSSOLA_API_CA_FILE)
    ) as client:
        try:
            client.get("/health").raise_for_status()
        except httpx.HTTPError as exc:
            log.error("rag-api non raggiungibile su %s (%s): avvia lo stack.", args.api_url, exc)
            sys.exit(2)

        rows: list[dict[str, Any]] = []
        start = time.perf_counter()
        for n, q in enumerate(questions, start=1):
            row: dict[str, Any] = {
                key: q.get(key)
                for key in ("id", "tipo", "domanda", "fonte_attesa", "ufficio_atteso")
            }
            try:
                row |= evaluate_search(q, call(client, "/search", q))
                if not args.solo_search:
                    row |= evaluate_ask(q, call(client, "/ask", q))
                    # una fonte vietata in /search rende ko la domanda anche se /ask è pulita
                    row["ask_ok"] = row["ask_ok"] and not row["search_violations"]
            except httpx.HTTPError as exc:
                # un errore non deve far perdere le domande già valutate
                row["error"] = f"{type(exc).__name__}: {exc}"
            rows.append(row)
            log.info(
                "%2d/%d %s rank=%s ask=%s %s (trascorsi %.0f s)",
                n,
                len(questions),
                row["id"],
                row.get("rank") or "-",
                {True: "ok", False: "KO"}.get(row.get("ask_ok"), "-"),
                "; ".join(problems(row)),
                time.perf_counter() - start,
            )

    summary = summarize(rows)
    meta = {
        "data": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "commit": git_info(),
        "versione": golden["versione"],
        "llm": f"{settings.llm_provider} / {settings.llm_model}",
        "identita": settings.auth_mode,
        "k": settings.retrieval_k,
        "soglia": settings.retrieval_max_distance
        if settings.retrieval_max_distance is not None
        else "spenta",
    }

    OUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    raw = OUT_DIR / f"risultati_{stamp}.json"
    raw.write_text(
        json.dumps({"meta": meta, "summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    report = OUT_DIR / f"report_parziale_{stamp}.md" if args.ids else REPORT
    # newline="\n": anche su Windows il report versionato resta con fine riga LF
    report.write_text(render_report(meta, summary, rows), encoding="utf-8", newline="\n")
    log.info("Report: %s | risultati grezzi: %s", report.relative_to(ROOT), raw.relative_to(ROOT))

    if summary["violations"]:
        log.error("VIOLAZIONI DEI PERMESSI: %s", ", ".join(summary["violations"]))
        sys.exit(1)


if __name__ == "__main__":
    main()
