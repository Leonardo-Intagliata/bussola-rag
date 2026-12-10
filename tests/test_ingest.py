# tests/test_ingest.py
"""Test dell'ingestione che non richiedono database né Ollama."""

import uuid
from pathlib import Path

import pytest

from bussola.ingest import load_and_split, parse_permissions, stale_paths

DOC_ID = "6f1c2a9e-1d2b-4c3d-9e8f-0a1b2c3d4e5f"


def test_permessi_dal_percorso() -> None:
    assert parse_permissions(Path("qualita/interno/PQ-08.pdf")) == ("qualita", "interno")
    assert parse_permissions(Path("hr/riservato/sotto/cartella/x.md")) == ("hr", "riservato")


@pytest.mark.parametrize(
    "rel",
    [
        "PQ-08.pdf",  # manca reparto/riservatezza
        "qualita/PQ-08.pdf",  # manca la riservatezza
        "marketing/interno/x.md",  # reparto sconosciuto
        "qualita/segreto/x.md",  # riservatezza sconosciuta
    ],
)
def test_percorsi_non_validi(rel: str) -> None:
    with pytest.raises(ValueError):
        parse_permissions(Path(rel))


def _md(tmp_path: Path) -> tuple[Path, Path]:
    folder = tmp_path / "it" / "pubblico"
    folder.mkdir(parents=True)
    path = folder / "guida_prova.md"
    path.write_text("# Guida di prova\n\n" + "Paragrafo di prova sulla VPN. " * 120, "utf-8")
    return path, path.relative_to(tmp_path)


def test_metadati_dei_chunk(tmp_path: Path) -> None:
    path, rel = _md(tmp_path)
    chunks = load_and_split(path, rel, DOC_ID, "it", "pubblico")

    assert len(chunks) > 1  # ~3.600 caratteri -> più chunk da 1.000
    meta = chunks[0].metadata
    assert meta["source"] == "it/pubblico/guida_prova.md"
    assert meta["title"] == "guida prova"
    assert meta["department"] == "it"
    assert meta["confidentiality_level"] == 0
    assert meta["page"] is None  # il Markdown non ha pagine
    assert set(meta) == {"doc_id", "source", "title", "page", "department", "confidentiality_level"}


def test_id_deterministici(tmp_path: Path) -> None:
    path, rel = _md(tmp_path)
    primo = [c.id for c in load_and_split(path, rel, DOC_ID, "it", "pubblico")]
    secondo = [c.id for c in load_and_split(path, rel, DOC_ID, "it", "pubblico")]

    assert primo == secondo  # stesso documento -> stessi ID: nessun duplicato
    assert len(set(primo)) == len(primo)
    assert primo[0] == str(uuid.uuid5(uuid.UUID(DOC_ID), "0"))


def test_file_spostato_o_cancellato_va_rimosso() -> None:
    indicizzati = [
        "produzione/interno/piano.docx",  # spostato in riservato/: la vecchia copia va tolta
        "qualita/interno/PQ-08.pdf",
        "it/pubblico/vecchia_guida.md",  # cancellato
    ]
    presenti = {"produzione/riservato/piano.docx", "qualita/interno/PQ-08.pdf"}
    assert stale_paths(indicizzati, presenti) == [
        "it/pubblico/vecchia_guida.md",
        "produzione/interno/piano.docx",
    ]


def test_nessun_file_sparito_nessuna_rimozione() -> None:
    assert stale_paths(["qualita/interno/PQ-08.pdf"], {"qualita/interno/PQ-08.pdf"}) == []
