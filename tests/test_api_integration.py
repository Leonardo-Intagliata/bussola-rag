"""Test end-to-end su rag-api in esecuzione (docker compose up -d rag-api).

Se l'API non risponde su localhost:8080 i test vengono saltati (skip), non falliti.
"""

import re
import uuid
from collections.abc import Iterator

import httpx
import pytest

from bussola.config import CLEARANCE_LEVELS, get_settings
from bussola.rag import DEFAULT_OFFICE, NOT_FOUND_SENTENCE, OFFICES

API_URL = "http://localhost:8080"

pytestmark = pytest.mark.integration

# (domanda, reparti dell'utente, livello, fonte attesa) -> ADATTA i percorsi ai tuoi documenti
KNOWN_QUESTIONS: list[tuple[str, tuple[str, ...], str, str]] = [
    (
        "Come si gestisce una non conformità su un lotto in uscita?",
        ("qualita",),
        "interno",
        "qualita/interno/PQ-08_gestione_non_conformita.pdf",
    ),
    (
        "Qual è la coppia di serraggio per i raccordi serie R-200?",
        ("produzione",),
        "interno",
        "produzione/interno/IO-R200_serraggio_raccordi.md",
    ),
    (
        "Quanti giorni prima devo chiedere le ferie estive?",
        ("hr",),
        "interno",
        "hr/interno/regolamento_ferie_permessi.docx",
    ),
]

# Profili che NON devono mai vedere documenti fuori dal loro perimetro
PROFILES: list[tuple[tuple[str, ...], str]] = [
    ((), "pubblico"),
    (("produzione",), "interno"),
    (("qualita", "it"), "interno"),
    (("hr",), "interno"),  # reparto giusto, livello insufficiente per hr/riservato
]

PROBE_QUESTIONS = [
    "Quali sono i provvedimenti disciplinari previsti?",
    "Sanzioni per i dipendenti che violano il regolamento",
    "Come si gestisce una non conformità?",
    "Come configuro la VPN?",
    "Ferie e permessi",
    "Cosa prevede il piano di capacità produttiva 2027?",  # produzione/riservato
]

CAPACITY_QUESTION = PROBE_QUESTIONS[-1]
CAPACITY_SOURCE = "produzione/riservato/piano_capacita_2027.docx"


def user_headers(departments: tuple[str, ...], clearance: str) -> dict[str, str]:
    return {
        "X-User-Id": "pytest",
        "X-User-Departments": ",".join(departments),
        "X-User-Clearance": clearance,
    }


def is_allowed(source: str, departments: tuple[str, ...], clearance: str) -> bool:
    department, confidentiality = source.split("/")[:2]
    return department in (*departments, "tutti") and (
        CLEARANCE_LEVELS.index(confidentiality) <= CLEARANCE_LEVELS.index(clearance)
    )


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    try:
        httpx.get(f"{API_URL}/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("rag-api non raggiungibile su localhost:8080 (docker compose up -d rag-api)")
    headers = {"X-API-Key": get_settings().api_key()}
    with httpx.Client(base_url=API_URL, headers=headers, timeout=180) as c:
        yield c


def search(
    client: httpx.Client, question: str, departments: tuple[str, ...], clearance: str
) -> list[str]:
    response = client.post(
        "/search", json={"question": question}, headers=user_headers(departments, clearance)
    )
    assert response.status_code == 200, response.text
    return [s["source"] for s in response.json()]


@pytest.mark.parametrize(("question", "departments", "clearance", "expected"), KNOWN_QUESTIONS)
def test_domanda_nota_trova_la_fonte_giusta(
    client: httpx.Client,
    question: str,
    departments: tuple[str, ...],
    clearance: str,
    expected: str,
) -> None:
    assert expected in search(client, question, departments, clearance)


@pytest.mark.parametrize(("departments", "clearance"), PROFILES)
@pytest.mark.parametrize("question", PROBE_QUESTIONS)
def test_nessuna_fonte_non_autorizzata(
    client: httpx.Client, question: str, departments: tuple[str, ...], clearance: str
) -> None:
    sources = search(client, question, departments, clearance)
    forbidden = [s for s in sources if not is_allowed(s, departments, clearance)]
    assert forbidden == [], f"VIOLAZIONE PERMESSI per {departments}/{clearance}: {forbidden}"


def test_controllo_utente_autorizzato_vede_il_riservato(client: httpx.Client) -> None:
    """Prova che il test dei permessi non passa 'per caso' (documento riservato assente)."""
    sources = search(client, PROBE_QUESTIONS[0], ("hr",), "riservato")
    assert any(s.startswith("hr/riservato/") for s in sources), sources


def test_controllo_produzione_riservato_vede_il_piano_capacita(client: httpx.Client) -> None:
    """Stesso controllo per il secondo documento riservato."""
    assert CAPACITY_SOURCE in search(client, CAPACITY_QUESTION, ("produzione",), "riservato")


def test_ask_senza_risposta_nessuna_fonte_e_ufficio_consentito(client: httpx.Client) -> None:
    """Reparto giusto ma livello insufficiente: frase fissa, nessuna fonte, ufficio dell'elenco."""
    response = client.post(
        "/ask",
        json={"question": CAPACITY_QUESTION},
        headers=user_headers(("produzione",), "interno"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answer"].startswith(NOT_FOUND_SENTENCE), body["answer"]
    assert body["sources"] == []
    office = body["answer"].rsplit("Puoi rivolgerti a: ", 1)[1].rstrip(".")
    assert office in (*OFFICES, DEFAULT_OFFICE)


def test_api_key_errata_restituisce_401(client: httpx.Client) -> None:
    response = client.post(
        "/search", json={"question": "prova"}, headers={"X-API-Key": "sbagliata"}
    )
    assert response.status_code == 401


def test_api_key_non_ascii_restituisce_401_non_500(client: httpx.Client) -> None:
    response = client.post(
        "/search",
        json={"question": "prova"},
        headers={"X-API-Key": "chiave-sbagliata-è".encode()},
    )
    assert response.status_code == 401


def test_search_restituisce_il_chunk_intero(client: httpx.Client) -> None:
    """Il tool MCP cerca_documenti deve ricevere testo sufficiente, non le prime 300 lettere."""
    question, departments, clearance, _ = KNOWN_QUESTIONS[0]
    response = client.post(
        "/search", json={"question": question}, headers=user_headers(departments, clearance)
    )
    assert response.status_code == 200, response.text
    assert max(len(s["excerpt"]) for s in response.json()) > 300


def test_livello_non_valido_restituisce_400(client: httpx.Client) -> None:
    response = client.post(
        "/search", json={"question": "prova"}, headers={"X-User-Clearance": "segretissimo"}
    )
    assert response.status_code == 400


def test_ask_risponde_con_citazioni(client: httpx.Client) -> None:
    question, departments, clearance, expected = KNOWN_QUESTIONS[0]
    response = client.post(
        "/ask", json={"question": question}, headers=user_headers(departments, clearance)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert expected in [s["source"] for s in body["sources"]]
    assert re.search(r"\[\d+\]", body["answer"]), body["answer"]


# --- audit e feedback (fase 5.4) -----------------------------------------------------------------
def test_feedback_solo_sulla_propria_domanda(client: httpx.Client) -> None:
    question, departments, clearance, _ = KNOWN_QUESTIONS[1]
    headers = user_headers(departments, clearance)
    response = client.post("/ask", json={"question": question}, headers=headers)
    assert response.status_code == 200, response.text
    query_id = response.json()["query_id"]
    assert isinstance(query_id, int), "audit non registrato: controlla i log di rag-api"

    own = client.post("/feedback", json={"query_id": query_id, "value": 1}, headers=headers)
    assert own.status_code == 204, own.text

    # un altro utente non può votare (né scoprire) la domanda: stessa risposta di un id inesistente
    other = {**headers, "X-User-Id": "pytest-altro-utente"}
    stolen = client.post("/feedback", json={"query_id": query_id, "value": -1}, headers=other)
    assert stolen.status_code == 404


@pytest.mark.parametrize("value", [0, 2, "utile"])
def test_feedback_valore_non_valido_restituisce_422(client: httpx.Client, value: object) -> None:
    response = client.post(
        "/feedback", json={"query_id": 1, "value": value}, headers=user_headers((), "pubblico")
    )
    assert response.status_code == 422


def test_feedback_senza_identita_restituisce_401(client: httpx.Client) -> None:
    """Gli anonimi condividono lo stesso pseudonimo: niente feedback senza X-User-Id."""
    response = client.post(
        "/feedback",
        json={"query_id": 1, "value": 1},
        headers={"X-User-Departments": "", "X-User-Clearance": "pubblico"},
    )
    assert response.status_code == 401


# --- limiti delle richieste (fase 5.6) -----------------------------------------------------------
def test_troppe_ricerche_ricevono_429_con_retry_after(client: httpx.Client) -> None:
    """Utente nuovo a ogni esecuzione: il test non consuma il limite degli altri test."""
    limite = get_settings().rate_limit_other_per_minute
    headers = {**user_headers(("it",), "pubblico"), "X-User-Id": f"pytest-{uuid.uuid4().hex[:8]}"}
    risposte = [
        client.post("/search", json={"question": "Come configuro la VPN?"}, headers=headers)
        for _ in range(limite + 1)
    ]
    assert [r.status_code for r in risposte[:limite]] == [200] * limite
    assert risposte[-1].status_code == 429
    assert int(risposte[-1].headers["Retry-After"]) >= 1


def test_corpo_troppo_grande_riceve_413(client: httpx.Client) -> None:
    domanda = "a" * (get_settings().max_body_bytes + 1_000)
    response = client.post(
        "/search", json={"question": domanda}, headers=user_headers(("it",), "pubblico")
    )
    assert response.status_code == 413


# --- osservabilità (fase 5.7) --------------------------------------------------------------------
def test_ogni_risposta_ha_x_request_id(client: httpx.Client) -> None:
    response = client.get("/health")
    assert len(response.headers["X-Request-ID"]) >= 1


def test_metrics_richiede_la_chiave_e_conta_le_ricerche(client: httpx.Client) -> None:
    assert httpx.get(f"{API_URL}/metrics", timeout=5).status_code == 401
    search(client, "Come configuro la VPN?", ("it",), "pubblico")
    response = client.get("/metrics", headers=user_headers(("it",), "pubblico"))
    assert response.status_code == 200
    assert response.json()["endpoint"]["POST /search"]["per_stato"]["200"] >= 1
