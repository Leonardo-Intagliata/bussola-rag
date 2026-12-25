"""Test end-to-end su rag-api in esecuzione (docker compose up -d rag-api).

Se l'API non risponde su BUSSOLA_API_URL i test vengono saltati (skip), non falliti.
L'identità segue AUTH_MODE del .env, lo stesso che legge rag-api: header X-User-* oppure un
token firmato con la chiave privata dell'host (fase 6.1). I test "jwt" girano solo in quel caso.
"""

import re
import ssl
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from bussola.auth import identity_headers, issue_token, load_private_key
from bussola.config import CLEARANCE_LEVELS, get_settings
from bussola.rag import DEFAULT_OFFICE, NOT_FOUND_SENTENCE, OFFICES

# BUSSOLA_API_URL del .env: http://localhost:8080 in sviluppo, https://localhost:8443 in staging
# (Caddy, con la sua CA locale in BUSSOLA_API_CA_FILE)
API_URL = get_settings().bussola_api_url


def verify() -> ssl.SSLContext | bool:
    """La CA si legge quando serve, non all'import: pytest importa questo file anche per gli unit
    test, che devono funzionare pure se la CA non è ancora stata copiata dal container."""
    return get_settings().api_tls_verify()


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


JWT_MODE = get_settings().auth_mode == "jwt"
solo_jwt = pytest.mark.skipif(not JWT_MODE, reason="solo con AUTH_MODE=jwt")
solo_header = pytest.mark.skipif(JWT_MODE, reason="solo con AUTH_MODE=headers")


def user_headers(
    departments: tuple[str, ...], clearance: str, user_id: str = "pytest"
) -> dict[str, str]:
    """Identità nella modalità del .env: header X-User-* o "Authorization: Bearer <token>"."""
    return dict(identity_headers(get_settings(), user_id, departments, clearance))


def is_allowed(source: str, departments: tuple[str, ...], clearance: str) -> bool:
    department, confidentiality = source.split("/")[:2]
    return department in (*departments, "tutti") and (
        CLEARANCE_LEVELS.index(confidentiality) <= CLEARANCE_LEVELS.index(clearance)
    )


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    try:
        httpx.get(f"{API_URL}/health", timeout=3, verify=verify()).raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"rag-api non raggiungibile su {API_URL} (docker compose up -d rag-api)")
    headers = {"X-API-Key": get_settings().api_key()}
    with httpx.Client(base_url=API_URL, headers=headers, timeout=180, verify=verify()) as c:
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


@solo_header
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
    other = user_headers(departments, clearance, user_id="pytest-altro-utente")
    stolen = client.post("/feedback", json={"query_id": query_id, "value": -1}, headers=other)
    assert stolen.status_code == 404


@pytest.mark.parametrize("value", [0, 2, "utile"])
def test_feedback_valore_non_valido_restituisce_422(client: httpx.Client, value: object) -> None:
    response = client.post(
        "/feedback", json={"query_id": 1, "value": value}, headers=user_headers((), "pubblico")
    )
    assert response.status_code == 422


def test_feedback_senza_identita_restituisce_401(client: httpx.Client) -> None:
    """Gli anonimi condividono lo stesso pseudonimo: niente feedback senza identità.
    In modalità jwt la richiesta senza token viene respinta ancora prima (stesso 401)."""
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
    headers = user_headers(("it",), "pubblico", user_id=f"pytest-{uuid.uuid4().hex[:8]}")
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
    assert httpx.get(f"{API_URL}/metrics", timeout=5, verify=verify()).status_code == 401
    search(client, "Come configuro la VPN?", ("it",), "pubblico")
    response = client.get("/metrics", headers=user_headers(("it",), "pubblico"))
    assert response.status_code == 200
    assert response.json()["endpoint"]["POST /search"]["per_stato"]["200"] >= 1


# --- identità da token (fase 6.1, solo con AUTH_MODE=jwt) ----------------------------------------
def _token(
    *,
    key: rsa.RSAPrivateKey | None = None,
    issuer: str | None = None,
    audience: str | None = None,
    now: int | None = None,
) -> dict[str, str]:
    """Token per it/pubblico, con un singolo valore cambiato a scelta del test."""
    settings = get_settings()
    token = issue_token(
        key or load_private_key(settings.jwt_private_key_file),
        sub="pytest-jwt",
        departments=["it"],
        clearance="pubblico",
        issuer=issuer or settings.jwt_issuer,
        audience=audience or settings.jwt_audience,
        ttl_s=300,
        now=now,
    )
    return {"Authorization": f"Bearer {token}"}


def _search_status(client: httpx.Client, headers: dict[str, str]) -> httpx.Response:
    return client.post("/search", json={"question": "Come configuro la VPN?"}, headers=headers)


@solo_jwt
def test_jwt_solo_header_x_user_401(client: httpx.Client) -> None:
    """Gli header da soli non bastano più: serve il token firmato."""
    headers = {"X-User-Id": "pytest", "X-User-Departments": "it", "X-User-Clearance": "interno"}
    response = _search_status(client, headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"] == "Token mancante o non valido"  # nessun dettaglio in più


@solo_jwt
def test_jwt_header_x_user_ignorati(client: httpx.Client) -> None:
    """Token hr/interno + header che dichiarano hr/riservato: il documento riservato non compare.
    Il controllo che lo stesso documento esiste con un token riservato è
    test_controllo_utente_autorizzato_vede_il_riservato."""
    headers = {
        **user_headers(("hr",), "interno"),
        "X-User-Departments": "hr",
        "X-User-Clearance": "riservato",
    }
    response = client.post("/search", json={"question": PROBE_QUESTIONS[0]}, headers=headers)
    assert response.status_code == 200, response.text
    sources = [s["source"] for s in response.json()]
    assert not any(s.startswith("hr/riservato/") for s in sources), sources


@solo_jwt
def test_jwt_scaduto_401(client: httpx.Client) -> None:
    past = int(time.time()) - 3600
    assert _search_status(client, _token(now=past)).status_code == 401


@solo_jwt
def test_jwt_firmato_con_un_altra_chiave_401(client: httpx.Client) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _search_status(client, _token(key=other)).status_code == 401


@solo_jwt
def test_jwt_audience_o_issuer_sbagliati_401(client: httpx.Client) -> None:
    assert _search_status(client, _token(audience="altra-api")).status_code == 401
    assert _search_status(client, _token(issuer="altro-emittente")).status_code == 401


@solo_jwt
def test_jwt_chiave_api_controllata_prima_del_token(client: httpx.Client) -> None:
    """Token valido ma chiave dell'API sbagliata: 401 della chiave, non del token."""
    response = client.post(
        "/search",
        json={"question": "prova"},
        headers={**_token(), "X-API-Key": "sbagliata"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "API key non valida"


# --- profilo staging (fase 6.2-6.4: si attivano se BUSSOLA_API_URL è https) -----------------------
solo_staging = pytest.mark.skipif(
    not API_URL.startswith("https://"), reason="solo con il profilo staging (Caddy in HTTPS)"
)


@solo_staging
def test_staging_api_non_raggiungibile_in_http() -> None:
    """In staging solo Caddy è pubblicato: rag-api e mcp-server non hanno porte sull'host."""
    for url in ("http://localhost:8080/health", "http://localhost:8000/mcp"):
        with pytest.raises(httpx.TransportError):
            httpx.get(url, timeout=3)


@solo_staging
def test_staging_server_mcp_non_esposto() -> None:
    """Il server MCP HTTP non chiede credenziali: Caddy non deve portarci nessuno."""
    response = httpx.post(f"{API_URL}/mcp", json={}, timeout=5, verify=verify())
    assert response.status_code == 404


@solo_staging
@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_staging_documentazione_spenta(client: httpx.Client, path: str) -> None:
    assert client.get(path).status_code == 404


@solo_staging
def test_staging_certificato_verificato_solo_con_la_ca_di_caddy() -> None:
    """Senza la CA locale il certificato non è attendibile: niente verify=False nei client."""
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"{API_URL}/health", timeout=3, verify=True)
