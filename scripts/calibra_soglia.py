# scripts/calibra_soglia.py
"""Misura le distanze del retrieval sul golden set e suggerisce RETRIEVAL_MAX_DISTANCE.

Idea: una soglia è buona se tiene la fonte giusta di TUTTE le domande con risposta e scarta
il primo risultato delle domande senza risposta (golden set con fonte_attesa: null e domande
fuori tema qui sotto). Se le due fasce si sovrappongono, nessuna soglia le separa: lo script
lo dice invece di inventare un numero.

Prerequisiti: rag-api ricostruita con il campo "distance" e soglia SPENTA
(RETRIEVAL_MAX_DISTANCE commentata nel .env), altrimenti i risultati lontani non si vedono.

Uso, dalla radice del repository:
    uv run python scripts/calibra_soglia.py
    uv run python scripts/calibra_soglia.py --api-url http://localhost:8080
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

import httpx
import yaml

from bussola.config import get_settings

logging.basicConfig(level="INFO", format="%(message)s")
log = logging.getLogger("calibra_soglia")
# httpx registra ogni richiesta a livello INFO: rumore che copre la tabella dei risultati
logging.getLogger("httpx").setLevel(logging.WARNING)

GOLDEN_SET = Path(__file__).resolve().parents[1] / "eval" / "golden_set.yaml"

# Domande fuori tema: nessun documento aziendale dovrebbe risultare "vicino".
FUORI_TEMA = [
    "Chi ha vinto i mondiali di calcio del 2006?",
    "Come si prepara la pasta alla carbonara?",
    "Qual è la capitale dell'Australia?",
]
PROFILO_AMPIO = {
    "reparti": ["qualita", "produzione", "hr", "it", "sicurezza"],
    "livello": "interno",
}


def cerca(client: httpx.Client, domanda: str, utente: dict[str, Any]) -> list[dict[str, Any]]:
    risposta = client.post(
        "/search",
        json={"question": domanda},
        headers={
            "X-User-Id": "calibra-soglia",
            "X-User-Departments": ",".join(utente["reparti"]),
            "X-User-Clearance": utente["livello"],
        },
    )
    risposta.raise_for_status()
    risultati: list[dict[str, Any]] = risposta.json()
    if risultati and risultati[0].get("distance") is None:
        log.error("L'API non restituisce 'distance': ricostruisci rag-api con il codice nuovo.")
        sys.exit(1)
    return risultati


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibra la soglia di distanza del retrieval")
    parser.add_argument("--api-url", default="http://localhost:8080")
    args = parser.parse_args()

    settings = get_settings()
    if settings.retrieval_max_distance is not None:
        log.warning(
            "ATTENZIONE: RETRIEVAL_MAX_DISTANCE=%s nel .env. Per calibrare commentala e riavvia "
            "rag-api, altrimenti i risultati oltre la soglia attuale non compaiono.",
            settings.retrieval_max_distance,
        )

    golden = yaml.safe_load(GOLDEN_SET.read_text(encoding="utf-8"))
    pertinenti: list[tuple[str, float]] = []  # (id, distanza della fonte giusta)
    senza_risposta: list[tuple[str, float]] = []  # (id, distanza del primo risultato)

    with httpx.Client(
        base_url=args.api_url, headers={"X-API-Key": settings.rag_api_key}, timeout=60
    ) as client:
        log.info("%-5s %-9s %s", "id", "distanza", "esito")
        for q in golden["domande"]:
            risultati = cerca(client, q["domanda"], q["utente"])
            atteso = q.get("fonte_attesa")
            if atteso:
                distanze = [r["distance"] for r in risultati if r["source"] == atteso]
                if not distanze:
                    log.info(
                        "%-5s %-9s fonte attesa NON nei primi k: problema di retrieval",
                        q["id"],
                        "-",
                    )
                    continue
                pertinenti.append((q["id"], min(distanze)))
                log.info("%-5s %-9.3f fonte giusta", q["id"], min(distanze))
            elif risultati:
                senza_risposta.append((q["id"], risultati[0]["distance"]))
                log.info(
                    "%-5s %-9.3f primo risultato (domanda senza risposta)",
                    q["id"],
                    risultati[0]["distance"],
                )

        for i, domanda in enumerate(FUORI_TEMA, start=1):
            risultati = cerca(client, domanda, PROFILO_AMPIO)
            if risultati:
                senza_risposta.append((f"FT{i}", risultati[0]["distance"]))
                log.info(
                    "%-5s %-9.3f primo risultato (fuori tema)", f"FT{i}", risultati[0]["distance"]
                )

    if not pertinenti or not senza_risposta:
        log.error("Servono domande con e senza risposta per suggerire una soglia.")
        sys.exit(1)

    peggior_pertinente = max(pertinenti, key=lambda x: x[1])
    miglior_non_pertinente = min(senza_risposta, key=lambda x: x[1])
    log.info("")
    log.info("Fonte giusta più lontana:          %s a %.3f", *peggior_pertinente)
    log.info("Risultato senza risposta più vicino: %s a %.3f", *miglior_non_pertinente)

    if peggior_pertinente[1] < miglior_non_pertinente[1]:
        soglia = round((peggior_pertinente[1] + miglior_non_pertinente[1]) / 2, 2)
        log.info("Le fasce sono separate. Soglia suggerita: RETRIEVAL_MAX_DISTANCE=%.2f", soglia)
    else:
        log.info(
            "Le fasce si SOVRAPPONGONO: nessuna soglia separa le domande. Lascia la soglia spenta "
            "(o appena sopra %.3f per non perdere risposte giuste): la frase fissa del prompt "
            "resta la difesa principale.",
            peggior_pertinente[1],
        )


if __name__ == "__main__":
    main()
