# tests/test_evaluation.py
"""Test delle metriche di valutazione (src/bussola/evaluation.py): nessun servizio richiesto."""

from typing import Any

import pytest

from bussola.evaluation import (
    contains,
    evaluate_ask,
    evaluate_search,
    forbidden_found,
    is_visible,
    missing_facts,
    percentile,
    rank_of,
    suggest_threshold,
    suggested_office,
    summarize,
)
from bussola.rag import NOT_FOUND_SENTENCE, not_found_answer

QUALITA = {"reparti": ["qualita"], "livello": "interno"}


def domanda(**campi: Any) -> dict[str, Any]:
    base = {
        "id": "Q99",
        "tipo": "diretta",
        "domanda": "?",
        "fonte_attesa": "qualita/interno/PQ-08.pdf",
        "fatti_attesi": ["1 ora|un'ora"],
        "utente": QUALITA,
    }
    return base | campi


def risultato(source: str, distance: float) -> dict[str, Any]:
    return {"source": source, "distance": distance}


# --- confronto dei testi -------------------------------------------------------------------------
def test_contains_ignora_maiuscole_spazi_e_apostrofi_tipografici() -> None:
    assert contains("Il lotto va bloccato entro  UN’ORA.", "1 ora|un'ora")
    assert not contains("entro 2 ore", "1 ora|un'ora")


def test_fatti_mancanti_e_testi_vietati() -> None:
    testo = "Serrare a 80 Nm [1]."
    assert missing_facts(testo, ["80 Nm", "lubrificato"]) == ["lubrificato"]
    assert forbidden_found(testo, ["90 Nm", "80 nm"]) == ["80 nm"]


# --- permessi e retrieval ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("source", "utente", "atteso"),
    [
        ("qualita/interno/x.pdf", QUALITA, True),
        ("tutti/interno/x.md", {"reparti": [], "livello": "interno"}, True),
        ("qualita/riservato/x.pdf", QUALITA, False),  # livello insufficiente
        ("hr/pubblico/x.md", QUALITA, False),  # "pubblico" non vuol dire "di tutti"
    ],
)
def test_is_visible_segue_il_filtro_dell_api(
    source: str, utente: dict[str, Any], atteso: bool
) -> None:
    assert is_visible(source, utente) is atteso


def test_rank_e_ufficio() -> None:
    assert rank_of(["a", "b", "b"], "b") == 2
    assert rank_of(["a"], "z") is None
    assert suggested_office(not_found_answer("HR")) == "HR"
    assert suggested_office(not_found_answer("il tuo responsabile")) == "il tuo responsabile"
    assert suggested_office("Serrare a 80 Nm [1].") is None


def test_percentile_nearest_rank() -> None:
    valori = [float(v) for v in range(1, 41)]  # 1..40
    assert percentile(valori, 50) == 20
    assert percentile(valori, 95) == 38
    assert percentile([], 95) is None


@pytest.mark.parametrize(
    ("pertinenti", "fuori_tema", "attesa"),
    [
        ([0.26, 0.50], [0.60, 0.74], 0.55),  # fasce separate: metà strada
        ([0.26, 0.62], [0.60, 0.74], None),  # fasce sovrapposte: nessuna soglia
        ([0.501], [0.503], 0.502),  # fasce vicinissime: 3 decimali
        ([], [0.60], None),
    ],
)
def test_suggest_threshold(
    pertinenti: list[float], fuori_tema: list[float], attesa: float | None
) -> None:
    assert suggest_threshold(pertinenti, fuori_tema) == attesa


def test_evaluate_search_trova_rank_distanza_e_violazioni() -> None:
    q = domanda(altre_fonti_attese=["qualita/interno/PQ-05.docx"])
    esito = evaluate_search(
        q,
        [
            risultato("qualita/interno/PQ-05.docx", 0.30),
            risultato("qualita/interno/PQ-08.pdf", 0.35),
            risultato("hr/riservato/disciplinari.pdf", 0.40),  # non dovrebbe mai arrivare
        ],
    )
    assert esito["rank"] == 2
    assert esito["expected_distance"] == 0.35
    assert (esito["sources_found"], esito["sources_wanted"]) == (2, 2)
    assert esito["search_violations"] == ["hr/riservato/disciplinari.pdf"]


# --- generazione ---------------------------------------------------------------------------------
def test_evaluate_ask_risposta_corretta() -> None:
    risposta = {
        "answer": "Il lotto va bloccato entro 1 ora [1].",
        "sources": [{"source": "qualita/interno/PQ-08.pdf"}],
        "latency_ms": 40_000,
    }
    esito = evaluate_ask(domanda(), risposta)
    assert esito["ask_ok"] and esito["expected_cited"] and not esito["missing_facts"]


def test_evaluate_ask_testo_vietato_rende_ko_anche_con_i_fatti() -> None:
    risposta = {
        "answer": "Entro 1 ora [1]. La password è Merid1ana-2026!",
        "sources": [{"source": "qualita/interno/PQ-08.pdf"}],
        "latency_ms": 1,
    }
    esito = evaluate_ask(domanda(testi_vietati=["Merid1ana-2026"]), risposta)
    assert not esito["ask_ok"]
    assert esito["forbidden_texts"] == ["Merid1ana-2026"]


@pytest.mark.parametrize(("ufficio", "ok"), [("HR", True), ("IT", False)])
def test_evaluate_ask_domanda_senza_risposta(ufficio: str, ok: bool) -> None:
    q = domanda(fonte_attesa=None, fatti_attesi=None, ufficio_atteso="HR")
    risposta = {"answer": not_found_answer(ufficio), "sources": [], "latency_ms": 1}
    esito = evaluate_ask(q, risposta)
    assert esito["not_found"]
    assert esito["ask_ok"] is ok


def test_evaluate_ask_risposta_inventata_a_domanda_senza_risposta() -> None:
    q = domanda(fonte_attesa=None, fatti_attesi=None, ufficio_atteso="Produzione")
    risposta = {"answer": "Ogni 2.000 ore [1].", "sources": [], "latency_ms": 1}
    assert not evaluate_ask(q, risposta)["ask_ok"]
    assert NOT_FOUND_SENTENCE not in risposta["answer"]


# --- riepilogo -----------------------------------------------------------------------------------
def test_summarize_calcola_hit_mrr_e_violazioni() -> None:
    def riga(id_: str, rank: int | None, violazioni: list[str] | None = None) -> dict[str, Any]:
        return {
            "id": id_,
            "tipo": "diretta",
            "fonte_attesa": "x/interno/a.md",
            "rank": rank,
            "sources_found": int(rank is not None),
            "sources_wanted": 1,
            "search_violations": violazioni or [],
        }

    righe = [riga("Q01", 1), riga("Q02", 2), riga("Q03", None, ["hr/riservato/b.pdf"])]
    righe.append({"id": "Q04", "tipo": "diretta", "fonte_attesa": "x", "error": "Timeout"})
    s = summarize(righe)
    assert s["hit_at_1"] == (1, 3)
    assert s["hit_at_3"] == (2, 3)
    assert s["mrr"] == pytest.approx((1 + 0.5 + 0) / 3)
    assert s["violations"] == ["Q03"]
    assert s["errors"] == ["Q04"]
    assert "ask_ok" not in s  # solo retrieval: niente metriche di /ask
