# mcp_server/tests/test_server.py
"""Test del server MCP con il Client in memoria dell'SDK 2.x: passano dal protocollo vero,
ma senza rete e senza API (le chiamate HTTP sono sostituite da funzioni finte)."""

import json
from typing import Any

import pytest
import server
from mcp.client import Client

RISULTATI_SEARCH = [
    {
        "id": 1,
        "title": "PQ-08 Gestione non conformità",
        "source": "qualita/interno/PQ-08_gestione_non_conformita.pdf",
        "page": 4,
        "excerpt": "La non conformità va registrata entro 24 ore...",
    },
    {
        "id": 2,
        "title": "PQ-05 Controllo accettazione materiali",
        "source": "qualita/interno/PQ-05_controllo_accettazione_materiali.docx",
        "page": None,
        "excerpt": "Il lotto viene messo in quarantena...",
    },
]


@pytest.fixture
def api_finta(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Sostituisce _post e _get; restituisce l'elenco delle chiamate ricevute."""
    chiamate: list[tuple[str, Any]] = []

    async def fake_post(path: str, payload: dict[str, Any]) -> Any:
        chiamate.append((path, payload))
        if path == "/search":
            return RISULTATI_SEARCH
        if path == "/ask":
            return {
                "answer": "Registra la non conformità entro 24 ore [1].",
                "sources": RISULTATI_SEARCH[:1],
                "latency_ms": 10,
            }
        raise AssertionError(f"percorso inatteso: {path}")

    async def fake_get(path: str) -> Any:
        chiamate.append((path, None))
        return [{"title": "Guida VPN", "source": "it/pubblico/guida_vpn.md"}]

    monkeypatch.setattr(server, "_post", fake_post)
    monkeypatch.setattr(server, "_get", fake_get)
    return chiamate


@pytest.mark.asyncio
async def test_espone_due_tool_in_sola_lettura() -> None:
    async with Client(server.mcp) as client:
        risultato = await client.list_tools()
    tools = {t.name: t for t in risultato.tools}
    assert set(tools) == {"cerca_documenti", "chiedi_a_bussola"}
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True


@pytest.mark.asyncio
async def test_cerca_documenti_cita_fonte_e_pagina(api_finta: list[tuple[str, Any]]) -> None:
    async with Client(server.mcp) as client:
        risultato = await client.call_tool(
            "cerca_documenti", {"query": "non conformità", "max_risultati": 1}
        )
    assert not risultato.is_error
    testo = risultato.content[0].text
    assert "[1] PQ-08 Gestione non conformità" in testo
    assert "pag. 4" in testo
    assert "<documento>" in testo
    assert "[2]" not in testo  # max_risultati rispettato
    assert api_finta == [("/search", {"question": "non conformità", "channel": "mcp"})]


@pytest.mark.asyncio
async def test_parametri_fuori_schema_rifiutati(api_finta: list[tuple[str, Any]]) -> None:
    async with Client(server.mcp) as client:
        risultato = await client.call_tool(
            "cerca_documenti", {"query": "non conformità", "max_risultati": 50}
        )
    assert risultato.is_error
    assert api_finta == []  # rifiutata prima di chiamare l'API


@pytest.mark.asyncio
async def test_chiedi_a_bussola_riporta_le_fonti(api_finta: list[tuple[str, Any]]) -> None:
    async with Client(server.mcp) as client:
        risultato = await client.call_tool(
            "chiedi_a_bussola", {"domanda": "Come gestisco una non conformità?"}
        )
    testo = risultato.content[0].text
    assert "entro 24 ore [1]" in testo
    assert "Fonti:\n[1] PQ-08" in testo
    assert api_finta[0][1]["channel"] == "mcp"


@pytest.mark.asyncio
async def test_api_irraggiungibile_errore_chiaro(monkeypatch: pytest.MonkeyPatch) -> None:
    # porta 1 su localhost: nessun servizio in ascolto, la connessione viene rifiutata
    monkeypatch.setattr(server.settings, "bussola_api_url", "http://127.0.0.1:1")
    async with Client(server.mcp) as client:
        risultato = await client.call_tool("cerca_documenti", {"query": "VPN"})
    assert risultato.is_error
    assert "non è raggiungibile" in risultato.content[0].text


@pytest.mark.asyncio
async def test_resource_elenco_documenti(api_finta: list[tuple[str, Any]]) -> None:
    async with Client(server.mcp) as client:
        risultato = await client.read_resource("bussola://documenti")
    documenti = json.loads(risultato.contents[0].text)
    assert documenti[0]["source"] == "it/pubblico/guida_vpn.md"
    assert api_finta == [("/documents", None)]


@pytest.mark.asyncio
async def test_prompt_contiene_nome_procedura() -> None:
    async with Client(server.mcp) as client:
        risultato = await client.get_prompt("riassunto_procedura", {"nome_procedura": "PQ-08"})
    assert "PQ-08" in risultato.messages[0].content.text
