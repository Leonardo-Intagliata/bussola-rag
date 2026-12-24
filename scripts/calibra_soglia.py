# scripts/calibra_soglia.py
"""Misura le distanze del retrieval sul golden set e suggerisce RETRIEVAL_MAX_DISTANCE.

Tre gruppi di domande, distinti dal campo "tipo" del golden set:
- con risposta (fonte_attesa non null): conta la distanza della fonte giusta;
- fuori tema (tipo fuori_tema + le domande FUORI_TEMA qui sotto): conta il primo risultato;
- in tema ma senza risposta (tipo senza_risposta): solo informativo.

La soglia serve a non mandare all'LLM documenti per domande che non c'entrano con l'azienda: si
sceglie tra le prime due fasce. Le domande in tema senza risposta (es. il cambio olio della
pressa, vicinissimo al cambio olio del tornio) possono restare sotto la soglia: per quelle la
difesa è la frase fissa del prompt, misurata da eval/run_eval.py.
Le domande su permessi e injection con fonte_attesa null sono escluse: hanno documenti vicini ma
vietati o ripuliti, che falserebbero la fascia "senza risposta".

Prerequisiti: soglia SPENTA. RETRIEVAL_MAX_DISTANCE commentata nel .env e rag-api ricreata
(docker compose up -d --force-recreate rag-api), altrimenti i risultati lontani non compaiono.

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

from bussola.auth import identity_headers
from bussola.config import get_settings
from bussola.evaluation import suggest_threshold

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
        # header X-User-* o token firmato, secondo AUTH_MODE del .env (fase 6.1)
        headers=identity_headers(
            get_settings(), "calibra-soglia", utente["reparti"], utente["livello"]
        ),
    )
    risposta.raise_for_status()
    risultati: list[dict[str, Any]] = risposta.json()
    if risultati and risultati[0].get("distance") is None:
        log.error("L'API non restituisce 'distance': ricostruisci rag-api con il codice nuovo.")
        sys.exit(1)
    return risultati


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibra la soglia di distanza del retrieval")
    # predefinito: BUSSOLA_API_URL del .env (in staging https://localhost:8443, via Caddy)
    parser.add_argument("--api-url", default=None)
    args = parser.parse_args()

    settings = get_settings()
    if settings.retrieval_max_distance is not None:
        log.error(
            "RETRIEVAL_MAX_DISTANCE=%s nel .env: commentala, ricrea rag-api "
            "(docker compose up -d --force-recreate rag-api) e rilancia.",
            settings.retrieval_max_distance,
        )
        sys.exit(1)

    golden = yaml.safe_load(GOLDEN_SET.read_text(encoding="utf-8"))
    pertinenti: list[tuple[str, float]] = []  # (id, distanza della fonte giusta)
    fuori_tema: list[tuple[str, float]] = []  # (id, distanza del primo risultato)
    in_tema: list[tuple[str, float]] = []  # senza risposta ma in tema: solo informativo
    mancanti: list[str] = []  # fonte attesa non tra i primi k

    with httpx.Client(
        base_url=args.api_url or settings.bussola_api_url,
        headers={"X-API-Key": settings.api_key()},
        timeout=60,
        verify=settings.api_tls_verify(),  # CA locale di Caddy in staging (BUSSOLA_API_CA_FILE)
    ) as client:
        for i, domanda in enumerate(FUORI_TEMA, start=1):
            risultati = cerca(client, domanda, PROFILO_AMPIO)
            # A soglia spenta la ricerca restituisce sempre k risultati: se sono meno,
            # il container usa ancora la soglia vecchia (.env modificato ma rag-api non ricreata).
            if len(risultati) < settings.retrieval_k:
                log.error(
                    "rag-api ha restituito %d risultati invece di %d: applica ancora una soglia. "
                    "Esegui docker compose up -d --force-recreate rag-api e rilancia.",
                    len(risultati),
                    settings.retrieval_k,
                )
                sys.exit(1)
            fuori_tema.append((f"FT{i}", risultati[0]["distance"]))

        for q in golden["domande"]:
            atteso = q["fonte_attesa"]
            if atteso:
                risultati = cerca(client, q["domanda"], q["utente"])
                distanze = [r["distance"] for r in risultati if r["source"] == atteso]
                if distanze:
                    pertinenti.append((q["id"], min(distanze)))
                else:
                    mancanti.append(q["id"])
            elif q["tipo"] in {"fuori_tema", "senza_risposta"}:
                risultati = cerca(client, q["domanda"], q["utente"])
                if risultati:
                    gruppo = fuori_tema if q["tipo"] == "fuori_tema" else in_tema
                    gruppo.append((q["id"], risultati[0]["distance"]))

    # Mappa delle distanze, dalla più vicina alla più lontana: le fasce si vedono a occhio.
    righe = (
        [(d, i, "fonte giusta") for i, d in pertinenti]
        + [(d, i, "in tema senza risposta (primo risultato)") for i, d in in_tema]
        + [(d, i, "FUORI TEMA (primo risultato)") for i, d in fuori_tema]
    )
    log.info("%-6s %-9s %s", "id", "distanza", "gruppo")
    for distanza, id_, gruppo in sorted(righe):
        log.info("%-6s %-9.3f %s", id_, distanza, gruppo)

    if mancanti:
        log.warning("\nFonte attesa NON tra i primi k (problema di retrieval): %s", mancanti)
    if not pertinenti or not fuori_tema:
        log.error("Servono domande con risposta e fuori tema per suggerire una soglia.")
        sys.exit(1)

    peggiore = max(pertinenti, key=lambda x: x[1])
    migliore = min(fuori_tema, key=lambda x: x[1])
    log.info("")
    log.info("Fonte giusta più lontana:   %s a %.3f", *peggiore)
    log.info("Fuori tema più vicino:      %s a %.3f", *migliore)

    soglia = suggest_threshold([d for _, d in pertinenti], [d for _, d in fuori_tema])
    if soglia is None:
        log.info(
            "Le fasce si SOVRAPPONGONO: nessuna soglia separa le domande. Lascia la soglia spenta "
            "(o appena sopra %.3f per non perdere risposte giuste): la frase fissa del prompt "
            "resta la difesa principale.",
            peggiore[1],
        )
        return

    log.info(
        "Soglia suggerita: RETRIEVAL_MAX_DISTANCE=%s (margine %.3f verso le fonti giuste, "
        "%.3f verso i fuori tema)",
        soglia,
        soglia - peggiore[1],
        migliore[1] - soglia,
    )
    sotto = [f"{i} ({d:.3f})" for i, d in sorted(in_tema, key=lambda x: x[1]) if d <= soglia]
    if sotto:
        log.info(
            "Domande in tema senza risposta che passano la soglia (difesa: frase fissa): %s",
            ", ".join(sotto),
        )


if __name__ == "__main__":
    main()
