# src/bussola/auth.py
"""Identità dell'utente: dagli header X-User-* (sviluppo) o da un token JWT firmato (staging).

Modello (Fase 6.1):
- l'API key (X-API-Key) identifica il *client* (script, server MCP, intranet);
- il token identifica l'*utente*: reparti e livello di riservatezza sono claim firmati, che il
  client non può cambiare. È la stessa forma dei token di Entra ID o Cognito, dove gruppi e ruoli
  diventano i reparti.

Il token è firmato con RS256: la chiave privata resta sull'host (scripts/emetti_token.py),
l'API conosce solo la chiave pubblica e quindi può verificare i token ma non crearne.
"""

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from bussola.config import CLEARANCE_LEVELS, Settings

ALGORITHM = "RS256"
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub"]
# Tolleranza sugli orologi di chi emette e di chi verifica (exp, iat)
LEEWAY_S = 30
MIN_RSA_KEY_BITS = 2048
NEW_RSA_KEY_BITS = 3072
# Token per una singola richiesta degli strumenti sull'host (valutazione, test, script)
CLIENT_TOKEN_TTL_S = 300

ANONYMOUS = "anonimo"
# Formati ammessi per i claim (anche in modalità header per l'utente): niente spazi, a capo o
# caratteri di controllo che finirebbero nei log o nelle chiavi del rate limit
_SUB = re.compile(r"[A-Za-z0-9._@-]{1,64}")
_DEPARTMENT = re.compile(r"[a-z][a-z0-9_-]{0,31}")
MAX_DEPARTMENTS = 20
# Un token compatto JWS: tre parti base64url separate da punti
_COMPACT_JWS = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
MAX_TOKEN_CHARS = 8192

AuthMode = Literal["headers", "jwt"]


class AuthError(Exception):
    """Token mancante o non valido (401). Il messaggio è per i log, mai per il client."""


class BadIdentityHeaders(Exception):
    """Header X-User-* non validi in modalità headers (400)."""


@dataclass(frozen=True)
class Identity:
    user_id: str
    departments: tuple[str, ...]
    clearance: str


# --- chiavi --------------------------------------------------------------------------------------
def generate_private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=NEW_RSA_KEY_BITS)


def private_key_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def public_key_pem(key: rsa.RSAPrivateKey | rsa.RSAPublicKey) -> bytes:
    public = key.public_key() if isinstance(key, rsa.RSAPrivateKey) else key
    return public.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _check_size(key: rsa.RSAPrivateKey | rsa.RSAPublicKey) -> None:
    if key.key_size < MIN_RSA_KEY_BITS:
        raise ValueError(f"chiave RSA troppo corta: servono almeno {MIN_RSA_KEY_BITS} bit")


def load_public_key(path: Path) -> rsa.RSAPublicKey:
    """Carica la chiave pubblica PEM; ValueError se manca, non è RSA o è troppo corta."""
    try:
        key = serialization.load_pem_public_key(Path(path).read_bytes())
    except OSError as exc:
        raise ValueError(
            f"chiave pubblica JWT non leggibile: {path} ({exc.strerror}). "
            "Generala sull'host con: uv run python scripts/emetti_token.py chiavi"
        ) from None
    if not isinstance(key, rsa.RSAPublicKey):
        raise ValueError(f"la chiave pubblica JWT in {path} non è una chiave RSA")
    _check_size(key)
    return key


@lru_cache
def load_private_key(path: Path) -> rsa.RSAPrivateKey:
    """Carica la chiave privata PEM (solo sull'host). In cache: si legge una volta per processo."""
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    except OSError as exc:
        raise ValueError(
            f"chiave privata JWT non leggibile: {path} ({exc.strerror}). "
            "Generala con: uv run python scripts/emetti_token.py chiavi"
        ) from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError(f"la chiave privata JWT in {path} non è una chiave RSA")
    _check_size(key)
    return key


# --- validazione dei valori dell'identità ---------------------------------------------------------
def _valid_sub(value: Any) -> str:
    # "anonimo" è riservato a chi non dichiara un'identità (solo modalità headers)
    if not isinstance(value, str) or not _SUB.fullmatch(value) or value == ANONYMOUS:
        raise ValueError("identificativo utente non valido")
    return value


def _valid_departments(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or len(value) > MAX_DEPARTMENTS:
        raise ValueError("elenco dei reparti non valido")
    if not all(isinstance(d, str) and _DEPARTMENT.fullmatch(d) for d in value):
        raise ValueError("nome di reparto non valido")
    return tuple(dict.fromkeys(value))  # senza duplicati, nell'ordine originale


def _valid_clearance(value: Any) -> str:
    if value not in CLEARANCE_LEVELS:
        raise ValueError("livello di riservatezza non valido")
    return str(value)


# --- emissione (solo sull'host: serve la chiave privata) ------------------------------------------
def issue_token(
    private_key: rsa.RSAPrivateKey,
    *,
    sub: str,
    departments: tuple[str, ...] | list[str],
    clearance: str,
    issuer: str,
    audience: str,
    ttl_s: int,
    now: int | None = None,
) -> str:
    """Firma un token con i claim dell'utente. Rifiuta valori che l'API rifiuterebbe."""
    if ttl_s <= 0:
        raise ValueError("la durata del token deve essere positiva")
    issued_at = int(time.time()) if now is None else now
    payload = {
        "sub": _valid_sub(sub),
        "departments": list(_valid_departments(departments)),
        "clearance": _valid_clearance(clearance),
        "iss": issuer,
        "aud": audience,
        "iat": issued_at,
        "exp": issued_at + ttl_s,
    }
    return jwt.encode(payload, private_key, algorithm=ALGORITHM)


# --- verifica (rag-api: serve solo la chiave pubblica) --------------------------------------------
@dataclass(frozen=True)
class TokenVerifier:
    public_key: rsa.RSAPublicKey
    issuer: str
    audience: str
    max_ttl_s: int

    def verify(self, token: str) -> Identity:
        """Identità dal token, oppure AuthError. Non registra mai il token nei log."""
        if len(token) > MAX_TOKEN_CHARS or not _COMPACT_JWS.fullmatch(token):
            raise AuthError("formato del token non valido")
        try:
            claims = jwt.decode(
                token,
                self.public_key,
                algorithms=[ALGORITHM],  # mai "none", mai HS256 con la chiave pubblica
                audience=self.audience,
                issuer=self.issuer,
                leeway=LEEWAY_S,
                options={"require": REQUIRED_CLAIMS, "strict_aud": True},
            )
            ttl_s = claims["exp"] - claims["iat"]
        except (jwt.InvalidTokenError, TypeError) as exc:
            # TypeError: claim firmati ma del tipo sbagliato (es. "exp" o "iat" come stringa)
            raise AuthError(type(exc).__name__) from None
        # Durata massima: un token firmato ma valido per mesi è un rischio anche se autentico
        if ttl_s > self.max_ttl_s:
            raise AuthError("durata del token oltre il massimo")
        try:
            return Identity(
                user_id=_valid_sub(claims["sub"]),
                departments=_valid_departments(claims.get("departments")),
                clearance=_valid_clearance(claims.get("clearance")),
            )
        except ValueError as exc:
            raise AuthError(str(exc)) from None


def bearer_token(authorization: str | None) -> str:
    """Estrae il token da 'Authorization: Bearer <token>' (RFC 6750)."""
    if not authorization:
        raise AuthError("token mancante")
    scheme, _, token = authorization.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise AuthError("schema di autorizzazione non valido")
    return token


# --- identità della richiesta --------------------------------------------------------------------
def identity_from_headers(user_id: str, departments_csv: str, clearance: str) -> Identity:
    """SOLO SVILUPPO: l'identità la dichiara il client. Errori -> BadIdentityHeaders (400)."""
    if clearance not in CLEARANCE_LEVELS:
        raise BadIdentityHeaders("Livello di riservatezza non valido")
    departments = tuple(d.strip() for d in departments_csv.split(",") if d.strip())
    return Identity(user_id=user_id, departments=departments, clearance=clearance)


def resolve_identity(
    mode: AuthMode,
    *,
    authorization: str | None,
    x_user_id: str,
    x_user_departments: str,
    x_user_clearance: str,
    verifier: TokenVerifier | None,
) -> Identity:
    """In modalità jwt gli header X-User-* sono IGNORATI: conta solo il token firmato."""
    if mode == "jwt":
        if verifier is None:
            raise RuntimeError("AUTH_MODE=jwt senza chiave pubblica caricata")
        return verifier.verify(bearer_token(authorization))
    return identity_from_headers(x_user_id, x_user_departments, x_user_clearance)


# --- client sull'host (valutazione, test di integrazione, script) --------------------------------
def identity_headers(
    settings: Settings,
    user_id: str,
    departments: tuple[str, ...] | list[str],
    clearance: str,
) -> Mapping[str, str]:
    """Header con l'identità per una richiesta all'API, nella modalità del .env.

    In jwt firma un token di pochi minuti con la chiave privata dell'host: serve per gli
    strumenti che girano sulla macchina dello sviluppatore, mai dentro un container.
    """
    if settings.auth_mode == "jwt":
        token = issue_token(
            load_private_key(settings.jwt_private_key_file),
            sub=user_id,
            departments=departments,
            clearance=clearance,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            ttl_s=min(CLIENT_TOKEN_TTL_S, settings.jwt_max_ttl_minutes * 60),
        )
        return {"Authorization": f"Bearer {token}"}
    return {
        "X-User-Id": user_id,
        "X-User-Departments": ",".join(departments),
        "X-User-Clearance": clearance,
    }
