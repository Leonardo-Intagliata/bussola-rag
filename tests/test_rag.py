# tests/test_rag.py
"""Test unitari della risposta: soglia di distanza, citazioni, risposta "non trovato" e ufficio.

Nessun servizio richiesto: l'LLM è sostituito da FakeLLM, che registra i messaggi ricevuti.
"""

from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage

from bussola.rag import (
    DEFAULT_OFFICE,
    NOT_FOUND_SENTENCE,
    answer,
    cited_ids,
    filter_by_distance,
    is_not_found,
    parse_office,
)


class FakeLLM:
    """Restituisce le risposte nell'ordine dato e conserva i messaggi di ogni chiamata."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[BaseMessage]] = []

    def invoke(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls.append(messages)
        return AIMessage(self.replies.pop(0))


def doc(text: str = "testo", title: str = "PQ-08") -> Document:
    return Document(page_content=text, metadata={"title": title, "page": 2})


# --- soglia di distanza --------------------------------------------------------
def test_soglia_spenta_tiene_tutto_e_salva_la_distanza() -> None:
    docs = filter_by_distance([(doc(), 0.21), (doc(), 0.87)], None)
    assert [d.metadata["distance"] for d in docs] == [0.21, 0.87]


def test_soglia_scarta_i_chunk_lontani() -> None:
    docs = filter_by_distance([(doc("vicino"), 0.30), (doc("lontano"), 0.60)], 0.45)
    assert [d.page_content for d in docs] == ["vicino"]


def test_soglia_tiene_il_valore_uguale() -> None:
    assert len(filter_by_distance([(doc(), 0.45)], 0.45)) == 1


# --- citazioni -----------------------------------------------------------------
def test_cited_ids_legge_citazioni_singole_e_multiple() -> None:
    assert cited_ids("Blocco entro 1 ora [1]. Area Q-STOP [2][4].") == {1, 2, 4}


def test_cited_ids_senza_citazioni() -> None:
    assert cited_ids(NOT_FOUND_SENTENCE) == set()


# --- risposta "non trovato" ----------------------------------------------------
def test_is_not_found_riconosce_la_frase_anche_tra_virgolette() -> None:
    assert is_not_found(f'"{NOT_FOUND_SENTENCE}"')
    assert is_not_found(NOT_FOUND_SENTENCE + "\nPuoi rivolgerti a: Qualità.")
    assert not is_not_found("Il lotto va bloccato entro 1 ora [1].")


def test_parse_office_accetta_solo_uffici_dell_elenco() -> None:
    assert parse_office("Produzione") == "Produzione"
    assert parse_office(" qualita.\n") == "Qualità"
    assert parse_office("Ufficio: HR") == "HR"
    assert parse_office("Nessuno") == DEFAULT_OFFICE
    assert parse_office("Marketing") == DEFAULT_OFFICE  # ufficio inventato -> rifiutato
    assert parse_office("") == DEFAULT_OFFICE


def test_risposta_trovata_una_sola_chiamata() -> None:
    llm = FakeLLM("Il lotto va bloccato entro 1 ora [1].")
    testo = answer(llm, "Entro quando blocco il lotto?", [doc()])  # type: ignore[arg-type]
    assert testo == "Il lotto va bloccato entro 1 ora [1]."
    assert len(llm.calls) == 1


def test_non_trovato_ufficio_scelto_senza_documenti() -> None:
    llm = FakeLLM(NOT_FOUND_SENTENCE, "Produzione")
    testo = answer(llm, "Cosa prevede il piano di capacità 2027?", [doc()])  # type: ignore[arg-type]
    assert testo == f"{NOT_FOUND_SENTENCE}\nPuoi rivolgerti a: Produzione."
    assert cited_ids(testo) == set()  # quindi l'API non mostra fonti
    # la seconda chiamata (scelta dell'ufficio) non contiene nessun documento
    seconda = " ".join(str(m.content) for m in llm.calls[1])
    assert "<documento" not in seconda
    assert "piano di capacità 2027" in seconda


def test_nessun_documento_nessun_contenuto_all_llm() -> None:
    # nessun chunk sopra la soglia: niente prompt con documenti, solo la classificazione
    llm = FakeLLM("Marketing")
    testo = answer(llm, "Budget marketing 2027?", [])  # type: ignore[arg-type]
    assert testo == f"{NOT_FOUND_SENTENCE}\nPuoi rivolgerti a: {DEFAULT_OFFICE}."
    assert len(llm.calls) == 1
    assert "<documento" not in " ".join(str(m.content) for m in llm.calls[0])


def test_risposta_vuota_trattata_come_non_trovato() -> None:
    llm = FakeLLM("   ", "IT")
    testo = answer(llm, "Come configuro la VPN?", [doc()])  # type: ignore[arg-type]
    assert testo == f"{NOT_FOUND_SENTENCE}\nPuoi rivolgerti a: IT."
