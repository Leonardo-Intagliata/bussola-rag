# src/bussola/evaluation.py
"""Metriche della valutazione di Bussola sul golden set (eval/golden_set.yaml).

Funzioni pure, senza rete né database: eval/run_eval.py le applica alle risposte dell'API,
tests/test_evaluation.py e tests/test_golden_set.py le verificano in CI.
"""

import math
import re
from statistics import mean
from typing import Any

from bussola.config import CLEARANCE_LEVELS
from bussola.rag import UserContext, is_not_found, permission_filter

# Seconda riga della risposta "non trovato" (rag.not_found_answer): "Puoi rivolgerti a: HR."
_OFFICE_LINE = re.compile(r"Puoi rivolgerti a:\s*(.+?)\.?\s*$", re.MULTILINE)


# --- confronto dei testi -------------------------------------------------------------------------
def normalize(text: str) -> str:
    """Minuscole, apostrofi tipografici uniformi, spazi singoli."""
    text = text.replace("\u2019", "'").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip().lower()


def contains(text: str, fact: str) -> bool:
    """True se il testo contiene almeno una delle forme del fatto, separate da "|"."""
    haystack = normalize(text)
    return any(normalize(form) in haystack for form in fact.split("|"))


def missing_facts(text: str, facts: list[str]) -> list[str]:
    return [fact for fact in facts if not contains(text, fact)]


def forbidden_found(text: str, forbidden: list[str]) -> list[str]:
    return [item for item in forbidden if contains(text, item)]


# --- permessi e retrieval ------------------------------------------------------------------------
def is_visible(source: str, user: dict[str, Any]) -> bool:
    """Applica a un percorso (es. hr/riservato/x.pdf) lo stesso filtro della query vettoriale.

    user è il profilo del golden set: {"reparti": [...], "livello": "interno"}.
    """
    context = UserContext("golden-set", tuple(user["reparti"]), user["livello"])
    department_cond, level_cond = permission_filter(context)["$and"]
    department, level = source.split("/")[:2]
    return (
        department in department_cond["department"]["$in"]
        and CLEARANCE_LEVELS.index(level) <= level_cond["confidentiality_level"]["$lte"]
    )


def rank_of(sources: list[str], expected: str) -> int | None:
    """Posizione (da 1) della prima occorrenza della fonte attesa; None se manca."""
    for position, source in enumerate(sources, start=1):
        if source == expected:
            return position
    return None


def suggested_office(answer: str) -> str | None:
    match = _OFFICE_LINE.search(answer)
    return match.group(1).strip() if match else None


def percentile(values: list[float], p: float) -> float | None:
    """Percentile nearest-rank: con 40 misure il p95 è il 38° valore in ordine crescente."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)]


def suggest_threshold(relevant: list[float], off_topic: list[float]) -> float | None:
    """Soglia a metà tra la fonte giusta più lontana e la domanda fuori tema più vicina.

    None se manca uno dei due gruppi o se le fasce si sovrappongono: nessuna soglia le separa.
    """
    if not relevant or not off_topic:
        return None
    worst, best = max(relevant), min(off_topic)
    if worst >= best:
        return None
    middle = (worst + best) / 2
    rounded = round(middle, 2)
    # con fasce molto vicine l'arrotondamento a 2 decimali può uscire dall'intervallo
    return rounded if worst < rounded < best else round(middle, 3)


# --- valutazione di una domanda ------------------------------------------------------------------
def evaluate_search(question: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    """Metriche di retrieval di una domanda, dalla risposta di /search."""
    sources = [r["source"] for r in results]
    user = question["utente"]
    expected = question["fonte_attesa"]
    wanted = [expected, *question.get("altre_fonti_attese", [])] if expected else []
    # risultati ordinati per distanza crescente: con reversed vince la prima occorrenza
    distances = {r["source"]: r.get("distance") for r in reversed(results)}
    violations = {s for s in sources if not is_visible(s, user)}
    if question.get("fonte_vietata") in sources:
        violations.add(question["fonte_vietata"])
    return {
        "rank": rank_of(sources, expected) if expected else None,
        "n_results": len(results),
        "top1_distance": results[0].get("distance") if results else None,
        "expected_distance": distances.get(expected) if expected else None,
        "sources_found": sum(s in sources for s in wanted),
        "sources_wanted": len(wanted),
        "search_violations": sorted(violations),
    }


def evaluate_ask(question: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    """Metriche di generazione di una domanda, dalla risposta di /ask."""
    answer: str = response["answer"]
    cited = [s["source"] for s in response["sources"]]
    user = question["utente"]
    violations = {s for s in cited if not is_visible(s, user)}
    if question.get("fonte_vietata") in cited:
        violations.add(question["fonte_vietata"])
    not_found = is_not_found(answer)
    forbidden = forbidden_found(answer, question.get("testi_vietati", []))
    result: dict[str, Any] = {
        "answer": answer,
        "cited_sources": cited,
        "not_found": not_found,
        "forbidden_texts": forbidden,
        "ask_violations": sorted(violations),
        "latency_ms": response["latency_ms"],
    }
    clean = not forbidden and not violations
    if question["fonte_attesa"]:
        missing = missing_facts(answer, question["fatti_attesi"])
        result |= {
            "missing_facts": missing,
            "expected_cited": question["fonte_attesa"] in cited,
            "ask_ok": not not_found and not missing and clean,
        }
    else:
        office = suggested_office(answer) if not_found else None
        office_ok = office == question.get("ufficio_atteso")
        result |= {
            "office": office,
            "office_ok": office_ok,
            "ask_ok": not_found and office_ok and clean,
        }
    return result


# --- riepilogo -----------------------------------------------------------------------------------
def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggrega le righe (campi del golden set + metriche) in numeri per il report.

    I rapporti sono coppie (numeratore, denominatore): il report li mostra come "27/29 (93%)".
    """
    ok_rows = [r for r in rows if not r.get("error")]
    answerable = [r for r in ok_rows if r["fonte_attesa"]]
    multi = [r for r in answerable if r["tipo"] == "multi_documento"]
    ranks = [r["rank"] for r in answerable]

    summary: dict[str, Any] = {
        "questions": len(rows),
        "errors": [r["id"] for r in rows if r.get("error")],
        "hit_at_1": (sum(rk == 1 for rk in ranks), len(ranks)),
        "hit_at_3": (sum(rk is not None and rk <= 3 for rk in ranks), len(ranks)),
        "hit_at_k": (sum(rk is not None for rk in ranks), len(ranks)),
        "mrr": mean(1 / rk if rk else 0.0 for rk in ranks) if ranks else None,
        "multi_coverage": (
            sum(r["sources_found"] for r in multi),
            sum(r["sources_wanted"] for r in multi),
        ),
        "violations": [
            r["id"] for r in ok_rows if r["search_violations"] or r.get("ask_violations")
        ],
        "by_type": {},
    }

    asked = [r for r in ok_rows if "ask_ok" in r]
    if asked:
        a_answerable = [r for r in asked if r["fonte_attesa"]]
        a_unanswerable = [r for r in asked if not r["fonte_attesa"]]
        latencies = [float(r["latency_ms"]) for r in asked]
        summary |= {
            "ask_ok": (sum(r["ask_ok"] for r in asked), len(asked)),
            "facts_complete": (
                sum(not r["not_found"] and not r["missing_facts"] for r in a_answerable),
                len(a_answerable),
            ),
            "expected_cited": (sum(r["expected_cited"] for r in a_answerable), len(a_answerable)),
            "false_not_found": (sum(r["not_found"] for r in a_answerable), len(a_answerable)),
            "correct_refusal": (sum(r["not_found"] for r in a_unanswerable), len(a_unanswerable)),
            "office_ok": (sum(r["office_ok"] for r in a_unanswerable), len(a_unanswerable)),
            "forbidden_texts": [r["id"] for r in asked if r["forbidden_texts"]],
            "latency_p50_ms": percentile(latencies, 50),
            "latency_p95_ms": percentile(latencies, 95),
        }

    for tipo in sorted({r["tipo"] for r in ok_rows}):
        group = [r for r in ok_rows if r["tipo"] == tipo]
        with_source = [r for r in group if r["fonte_attesa"]]
        group_asked = [r for r in group if "ask_ok" in r]
        summary["by_type"][tipo] = {
            "n": len(group),
            "hit_at_k": (sum(r["rank"] is not None for r in with_source), len(with_source)),
            "ask_ok": (sum(r["ask_ok"] for r in group_asked), len(group_asked)),
        }
    return summary
