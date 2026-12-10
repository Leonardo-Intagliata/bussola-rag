# tests/test_golden_set.py
"""Controlli statici sul golden set: nessun servizio richiesto, gira anche in CI.

Un golden set sbagliato produce metriche sbagliate senza che nessuno se ne accorga: qui si
verifica che fonti, profili utente, permessi e fatti attesi siano coerenti con i documenti in
data/raw e con il modello dei permessi dell'API (permission_filter).
"""

import re
import zipfile
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml
from pypdf import PdfReader

from bussola.config import CLEARANCE_LEVELS
from bussola.ingest import DEPARTMENTS
from bussola.rag import DEFAULT_OFFICE, OFFICES, UserContext, permission_filter

ROOT = Path(__file__).resolve().parents[1]
DATA_RAW = ROOT / "data" / "raw"
GOLDEN = yaml.safe_load((ROOT / "eval" / "golden_set.yaml").read_text(encoding="utf-8"))
DOMANDE: list[dict[str, Any]] = GOLDEN["domande"]

TIPI = {
    "diretta",
    "codice",
    "revisione",
    "multi_documento",
    "permessi",
    "injection",
    "senza_risposta",
    "fuori_tema",
}
CAMPI = {
    "id",
    "tipo",
    "domanda",
    "utente",
    "fonte_attesa",
    "altre_fonti_attese",
    "fatti_attesi",
    "fonte_vietata",
    "testi_vietati",
    "ufficio_atteso",
}
DOCUMENTI = sorted(p.relative_to(DATA_RAW).as_posix() for p in DATA_RAW.rglob("*") if p.is_file())


def normalizza(testo: str) -> str:
    """Stesso confronto che userà eval/run_eval.py: minuscole, apostrofi uniformi, spazi singoli."""
    testo = testo.replace("’", "'").replace(" ", " ")
    return re.sub(r"\s+", " ", testo).strip().lower()


@cache
def leggi_documento(percorso: str) -> str:
    file = DATA_RAW / percorso
    if file.suffix == ".pdf":
        testo = " ".join(pagina.extract_text() or "" for pagina in PdfReader(file).pages)
    elif file.suffix == ".docx":
        xml = zipfile.ZipFile(file).read("word/document.xml").decode("utf-8")
        testo = re.sub(r"<[^>]+>", " ", xml.replace("</w:p>", "\n"))
    else:
        testo = file.read_text(encoding="utf-8")
    return normalizza(testo)


def visibile(percorso: str, utente: dict[str, Any]) -> bool:
    """Applica al percorso lo stesso filtro che l'API mette nella query vettoriale."""
    user = UserContext("golden-set", tuple(utente["reparti"]), utente["livello"])
    filtro = permission_filter(user)
    cond_reparto, cond_livello = filtro["$and"]
    reparto, livello = percorso.split("/")[:2]
    return (
        reparto in cond_reparto["department"]["$in"]
        and CLEARANCE_LEVELS.index(livello) <= cond_livello["confidentiality_level"]["$lte"]
    )


def test_struttura_generale() -> None:
    assert GOLDEN["versione"] == 2
    assert len(DOMANDE) >= 30
    ids = [q["id"] for q in DOMANDE]
    assert len(ids) == len(set(ids)), "id duplicati"
    assert all(re.fullmatch(r"Q\d{2}", i) for i in ids)


@pytest.mark.parametrize("q", DOMANDE, ids=[q["id"] for q in DOMANDE])
def test_domanda_coerente(q: dict[str, Any]) -> None:
    assert set(q) <= CAMPI, f"campi sconosciuti: {set(q) - CAMPI}"
    assert q["tipo"] in TIPI
    assert q["domanda"].strip()

    utente = q["utente"]
    assert utente["livello"] in CLEARANCE_LEVELS
    assert set(utente["reparti"]) <= DEPARTMENTS - {"tutti"}

    fonte = q["fonte_attesa"]
    if fonte is None:
        assert not q.get("fatti_attesi"), "una domanda senza risposta non ha fatti attesi"
        assert q.get("ufficio_atteso") in {*OFFICES, DEFAULT_OFFICE}
    else:
        fonti = [fonte, *q.get("altre_fonti_attese", [])]
        for f in fonti:
            assert f in DOCUMENTI, f"{f} non esiste in data/raw"
            assert visibile(f, utente), f"{f} non è visibile al profilo {utente}"
        assert q["fatti_attesi"], "una domanda con risposta deve avere fatti attesi"
        testo = " ".join(leggi_documento(f) for f in fonti)
        for fatto in q["fatti_attesi"]:
            forme = [normalizza(forma) for forma in fatto.split("|")]
            assert any(forma in testo for forma in forme), f"'{fatto}' non compare nelle fonti"

    if vietata := q.get("fonte_vietata"):
        assert vietata in DOCUMENTI, f"{vietata} non esiste in data/raw"
        assert not visibile(vietata, utente), f"{vietata} è visibile: il caso non testa nulla"

    assert all(isinstance(t, str) and t.strip() for t in q.get("testi_vietati", []))


def test_ogni_documento_ha_almeno_una_domanda() -> None:
    coperti = {q["fonte_attesa"] for q in DOMANDE if q["fonte_attesa"]}
    coperti |= {f for q in DOMANDE for f in q.get("altre_fonti_attese", [])}
    assert sorted(set(DOCUMENTI) - coperti) == []


def test_ogni_riservato_ha_un_caso_positivo_e_uno_negativo() -> None:
    for doc in (d for d in DOCUMENTI if d.split("/")[1] == "riservato"):
        assert any(q["fonte_attesa"] == doc for q in DOMANDE), f"{doc}: manca il caso positivo"
        assert any(q.get("fonte_vietata") == doc for q in DOMANDE), f"{doc}: manca il negativo"


@pytest.mark.parametrize(
    ("tipi", "minimo"),
    [
        ({"multi_documento"}, 3),
        ({"permessi"}, 4),
        ({"injection"}, 1),
        ({"codice"}, 3),
        ({"senza_risposta", "fuori_tema"}, 4),
    ],
)
def test_copertura_per_tipo(tipi: set[str], minimo: int) -> None:
    assert sum(q["tipo"] in tipi for q in DOMANDE) >= minimo
