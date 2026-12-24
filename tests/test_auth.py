# tests/test_auth.py
"""Identità da token JWT (Fase 6.1): token validi, attacchi noti e modalità header.

Unit test senza stack: le chiavi RSA vengono generate al volo.
"""

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from bussola.auth import (
    AuthError,
    BadIdentityHeaders,
    Identity,
    TokenVerifier,
    bearer_token,
    identity_headers,
    issue_token,
    load_private_key,
    load_public_key,
    private_key_pem,
    public_key_pem,
    resolve_identity,
)
from bussola.config import Settings

ISSUER = "bussola-test"
AUDIENCE = "bussola-api"
MAX_TTL_S = 3600


def _new_key() -> rsa.RSAPrivateKey:
    # 2048 bit: il minimo accettato, più veloce da generare nei test
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def key() -> rsa.RSAPrivateKey:
    return _new_key()


@pytest.fixture(scope="module")
def verifier(key: rsa.RSAPrivateKey) -> TokenVerifier:
    return TokenVerifier(key.public_key(), ISSUER, AUDIENCE, MAX_TTL_S)


def _claims(**overrides: object) -> dict[str, object]:
    now = int(time.time())
    claims: dict[str, object] = {
        "sub": "mario.rossi",
        "departments": ["qualita", "it"],
        "clearance": "interno",
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 600,
    }
    claims.update(overrides)
    return claims


def _sign(key: rsa.RSAPrivateKey, claims: dict[str, object]) -> str:
    return jwt.encode(claims, key, algorithm="RS256")


def _b64(data: dict[str, object]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# --- token validi --------------------------------------------------------------------------------
def test_token_valido_restituisce_l_identita(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier
) -> None:
    identity = verifier.verify(_sign(key, _claims()))
    assert identity == Identity("mario.rossi", ("qualita", "it"), "interno")


def test_issue_token_e_verify_sono_compatibili(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier
) -> None:
    token = issue_token(
        key,
        sub="anna.bianchi",
        departments=["hr"],
        clearance="riservato",
        issuer=ISSUER,
        audience=AUDIENCE,
        ttl_s=60,
    )
    assert verifier.verify(token) == Identity("anna.bianchi", ("hr",), "riservato")


def test_utente_senza_reparti_e_valido(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    token = _sign(key, _claims(departments=[], clearance="pubblico"))
    assert verifier.verify(token).departments == ()


def test_reparti_duplicati_ridotti(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    token = _sign(key, _claims(departments=["it", "it", "hr"]))
    assert verifier.verify(token).departments == ("it", "hr")


# --- token da rifiutare --------------------------------------------------------------------------
def test_token_scaduto(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    past = int(time.time()) - 3000
    with pytest.raises(AuthError, match="ExpiredSignature"):
        verifier.verify(_sign(key, _claims(iat=past, exp=past + 600)))


def test_token_emesso_nel_futuro(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    future = int(time.time()) + 600
    with pytest.raises(AuthError):
        verifier.verify(_sign(key, _claims(iat=future, exp=future + 600)))


@pytest.mark.parametrize("aud", ["altra-api", ["bussola-api"], ["bussola-api", "altra-api"]])
def test_audience_sbagliata_o_non_stretta(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier, aud: object
) -> None:
    with pytest.raises(AuthError):
        verifier.verify(_sign(key, _claims(aud=aud)))


def test_issuer_sbagliato(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    with pytest.raises(AuthError, match="InvalidIssuer"):
        verifier.verify(_sign(key, _claims(iss="un-altro-emittente")))


def test_firma_con_un_altra_chiave(verifier: TokenVerifier) -> None:
    with pytest.raises(AuthError, match="InvalidSignature"):
        verifier.verify(_sign(_new_key(), _claims()))


def test_payload_modificato_dopo_la_firma(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    """Chi cambia "clearance" nel token invalida la firma."""
    header, _, signature = _sign(key, _claims()).split(".")
    forged = f"{header}.{_b64(_claims(clearance='riservato'))}.{signature}"
    with pytest.raises(AuthError):
        verifier.verify(forged)


def test_alg_none_rifiutato(verifier: TokenVerifier) -> None:
    token = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(_claims())}.sig"
    with pytest.raises(AuthError):
        verifier.verify(token)


def test_alg_none_senza_firma_rifiutato(verifier: TokenVerifier) -> None:
    token = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(_claims())}."
    with pytest.raises(AuthError):
        verifier.verify(token)


def test_algorithm_confusion_hs256_con_la_chiave_pubblica(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier
) -> None:
    """Attacco classico: HS256 firmato usando come segreto la chiave pubblica (che è nota)."""
    signing_input = f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64(_claims())}"
    digest = hmac.new(public_key_pem(key), signing_input.encode(), hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    with pytest.raises(AuthError, match="InvalidAlgorithm"):
        verifier.verify(f"{signing_input}.{signature}")


@pytest.mark.parametrize("claim", ["exp", "iat", "iss", "aud", "sub", "departments", "clearance"])
def test_claim_mancante(key: rsa.RSAPrivateKey, verifier: TokenVerifier, claim: str) -> None:
    claims = _claims()
    del claims[claim]
    with pytest.raises(AuthError):
        verifier.verify(_sign(key, claims))


@pytest.mark.parametrize(
    "overrides",
    [
        {"clearance": "segretissimo"},
        {"clearance": "Riservato"},
        {"departments": "qualita,it"},  # stringa invece di lista
        {"departments": ["Qualita"]},
        {"departments": ["qualita it"]},
        {"departments": [1]},
        {"departments": [f"r{i}" for i in range(21)]},
        {"sub": ""},
        {"sub": "mario rossi"},
        {"sub": "mario\nrossi"},
        {"sub": "x" * 65},
        {"sub": "anonimo"},
    ],
)
def test_claim_non_validi(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier, overrides: dict[str, object]
) -> None:
    with pytest.raises(AuthError):
        verifier.verify(_sign(key, _claims(**overrides)))


def test_durata_oltre_il_massimo(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    now = int(time.time())
    with pytest.raises(AuthError, match="durata"):
        verifier.verify(_sign(key, _claims(iat=now, exp=now + MAX_TTL_S + 1)))


@pytest.mark.parametrize("claim", ["exp", "iat"])
def test_scadenza_come_stringa_rifiutata(
    key: rsa.RSAPrivateKey, verifier: TokenVerifier, claim: str
) -> None:
    """PyJWT accetta "1700000000" come numero: deve uscire un AuthError (401), non un 500."""
    claims = _claims()
    with pytest.raises(AuthError):
        verifier.verify(_sign(key, {**claims, claim: str(claims[claim])}))


@pytest.mark.parametrize("token", ["", "abc", "a.b", "a.b.c.d", "a.b.c d", "x" * 9000])
def test_formato_non_valido(verifier: TokenVerifier, token: str) -> None:
    with pytest.raises(AuthError):
        verifier.verify(token)


def test_token_firmato_ma_troppo_lungo(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    """Limite di dimensione prima della verifica: niente lavoro su token enormi, anche firmati."""
    with pytest.raises(AuthError, match="formato"):
        verifier.verify(_sign(key, _claims(note="x" * 9000)))


# --- header Authorization ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value", [None, "", "Bearer", "Bearer   ", "Basic dXRlbnRlOnBhc3N3b3Jk", "Token abc"]
)
def test_authorization_mancante_o_con_schema_sbagliato(value: str | None) -> None:
    with pytest.raises(AuthError):
        bearer_token(value)


@pytest.mark.parametrize(
    "value", ["Bearer abc.def.ghi", "bearer abc.def.ghi", "  Bearer abc.def.ghi "]
)
def test_authorization_bearer(value: str) -> None:
    assert bearer_token(value) == "abc.def.ghi"


# --- scelta della modalità -----------------------------------------------------------------------
def test_jwt_ignora_gli_header_x_user(key: rsa.RSAPrivateKey, verifier: TokenVerifier) -> None:
    """Il token dice pubblico: gli header che dichiarano hr/riservato non contano nulla."""
    token = _sign(key, _claims(sub="utente.pubblico", departments=[], clearance="pubblico"))
    identity = resolve_identity(
        "jwt",
        authorization=f"Bearer {token}",
        x_user_id="admin",
        x_user_departments="hr,produzione",
        x_user_clearance="riservato",
        verifier=verifier,
    )
    assert identity == Identity("utente.pubblico", (), "pubblico")


def test_jwt_senza_token_rifiutato_anche_con_gli_header(verifier: TokenVerifier) -> None:
    with pytest.raises(AuthError):
        resolve_identity(
            "jwt",
            authorization=None,
            x_user_id="admin",
            x_user_departments="hr",
            x_user_clearance="riservato",
            verifier=verifier,
        )


def test_jwt_senza_chiave_pubblica_e_un_errore_di_configurazione() -> None:
    with pytest.raises(RuntimeError):
        resolve_identity(
            "jwt",
            authorization="Bearer a.b.c",
            x_user_id="anonimo",
            x_user_departments="",
            x_user_clearance="pubblico",
            verifier=None,
        )


def test_modalita_header_invariata() -> None:
    identity = resolve_identity(
        "headers",
        authorization=None,
        x_user_id="mario.rossi",
        x_user_departments="qualita, it",
        x_user_clearance="interno",
        verifier=None,
    )
    assert identity == Identity("mario.rossi", ("qualita", "it"), "interno")


def test_modalita_header_livello_non_valido() -> None:
    with pytest.raises(BadIdentityHeaders):
        resolve_identity(
            "headers",
            authorization=None,
            x_user_id="mario.rossi",
            x_user_departments="",
            x_user_clearance="segretissimo",
            verifier=None,
        )


# --- chiavi e client sull'host -------------------------------------------------------------------
def test_chiave_pubblica_mancante_errore_chiaro(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non leggibile"):
        load_public_key(tmp_path / "manca.pem")


def test_chiave_pubblica_troppo_corta(tmp_path: Path) -> None:
    short = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    path = tmp_path / "corta.pem"
    path.write_bytes(public_key_pem(short))
    with pytest.raises(ValueError, match="troppo corta"):
        load_public_key(path)


def test_issue_token_rifiuta_valori_non_validi(key: rsa.RSAPrivateKey) -> None:
    """Lo script non deve poter emettere token che l'API rifiuterebbe."""
    cases = [
        ("ok", ["it"], "segretissimo", 60),
        ("ok", ["Hr"], "interno", 60),
        ("mario rossi", ["it"], "interno", 60),
        ("ok", ["it"], "interno", 0),
        ("ok", "qualita", "interno", 60),  # stringa: non deve diventare q, u, a, l...
    ]
    for sub, departments, clearance, ttl_s in cases:
        with pytest.raises(ValueError):
            issue_token(
                key,
                sub=sub,
                departments=departments,
                clearance=clearance,
                issuer=ISSUER,
                audience=AUDIENCE,
                ttl_s=ttl_s,
            )


def test_identity_headers_modalita_header() -> None:
    settings = Settings(_env_file=None, auth_mode="headers")  # type: ignore[call-arg]
    assert identity_headers(settings, "pytest", ("qualita", "it"), "interno") == {
        "X-User-Id": "pytest",
        "X-User-Departments": "qualita,it",
        "X-User-Clearance": "interno",
    }


def test_identity_headers_modalita_jwt(tmp_path: Path, key: rsa.RSAPrivateKey) -> None:
    private = tmp_path / "jwt_private.pem"
    private.write_bytes(private_key_pem(key))
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        auth_mode="jwt",
        jwt_issuer=ISSUER,
        jwt_audience=AUDIENCE,
        jwt_private_key_file=private,
    )
    headers = identity_headers(settings, "pytest", ("hr",), "riservato")
    assert set(headers) == {"Authorization"}  # niente X-User-*
    verifier = TokenVerifier(load_private_key(private).public_key(), ISSUER, AUDIENCE, MAX_TTL_S)
    identity = verifier.verify(bearer_token(headers["Authorization"]))
    assert identity == Identity("pytest", ("hr",), "riservato")
