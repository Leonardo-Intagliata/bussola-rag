# tests/test_agent.py
"""Test unitari dell'agente: nessun servizio richiesto.

Servono le dipendenze dell'extra "agent": uv run --extra agent pytest tests/test_agent.py
Senza l'extra il modulo viene saltato (skip), non fallisce.
"""

from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_mcp_adapters")

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from bussola.agent import select_tools, tool_calls  # noqa: E402


def fake_tool(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


def test_agente_vede_solo_cerca_documenti() -> None:
    tools = [fake_tool("cerca_documenti"), fake_tool("chiedi_a_bussola")]
    assert [t.name for t in select_tools(tools)] == ["cerca_documenti"]  # type: ignore[arg-type]


def test_tool_mancante_ferma_l_agente() -> None:
    with pytest.raises(RuntimeError, match="cerca_documenti"):
        select_tools([fake_tool("chiedi_a_bussola")])  # type: ignore[list-item]


def test_elenco_chiamate_ai_tool_in_ordine() -> None:
    messages = [
        HumanMessage("domanda in due parti"),
        AIMessage(
            "",
            tool_calls=[
                {"name": "cerca_documenti", "args": {"query": "serraggio R-200"}, "id": "1"},
                {"name": "cerca_documenti", "args": {"query": "lotto non conforme"}, "id": "2"},
            ],
        ),
        ToolMessage("passaggi...", tool_call_id="1"),
        ToolMessage("passaggi...", tool_call_id="2"),
        AIMessage("Risposta finale [IO-R200 serraggio raccordi]."),
    ]
    assert tool_calls(messages) == ["cerca_documenti", "cerca_documenti"]


def test_nessuna_chiamata_ai_tool() -> None:
    assert tool_calls([HumanMessage("ciao"), AIMessage("Ciao!")]) == []
