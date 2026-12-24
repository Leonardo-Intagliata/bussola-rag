# scripts/emetti_token.py
"""Chiavi e token JWT di Bussola (Fase 6.1). Gira SOLO sull'host: usa la chiave privata.

Uso, dalla radice del repository:
    uv run python scripts/emetti_token.py chiavi     # una volta: coppia RSA in secrets/
    uv run python scripts/emetti_token.py mcp        # token del server MCP (8 ore)
    uv run python scripts/emetti_token.py token --sub mario.rossi --reparti qualita \
        --livello interno                            # token di un utente, su stdout

- chiavi: secrets/private/jwt_private.pem (resta sull'host) e secrets/public/jwt_public.pem
  (montata in sola lettura in rag-api). Con --forza le rigenera: i token emessi prima smettono di
  valere e rag-api va riavviata, perché legge la chiave pubblica all'avvio.
- mcp: firma un token per l'identità del server MCP (MCP_USER_ID, MCP_USER_DEPARTMENTS,
  MCP_USER_CLEARANCE del .env) e lo scrive in secrets/mcp/mcp_token.jwt. Il server MCP lo rilegge
  a ogni richiesta: per rinnovarlo basta rilanciare il comando, senza riavvii.
- token: stampa un token (o lo scrive con --out), ad esempio per provare l'API con curl.

La cartella secrets/ è esclusa da git e dal contesto di build di Docker.
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from bussola.auth import (
    generate_private_key,
    issue_token,
    load_private_key,
    private_key_pem,
    public_key_pem,
)
from bussola.config import Settings, get_settings

logging.basicConfig(level="INFO", format="%(message)s")
log = logging.getLogger("emetti_token")

ROOT = Path(__file__).resolve().parents[1]
MCP_TOKEN_FILE = ROOT / "secrets" / "mcp" / "mcp_token.jwt"
MCP_DEFAULT_MINUTES = 480  # una giornata di lavoro


class McpIdentity(BaseSettings):
    """Identità del server MCP, dalle stesse variabili del .env che usa mcp_server/server.py."""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    mcp_user_id: str = "utente-mcp-dev"
    mcp_user_departments: str = "it"
    mcp_user_clearance: str = "pubblico"


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() else ROOT / path


def _write(path: Path, data: bytes, *, private: bool = False) -> None:
    """Scrittura atomica: file temporaneo nella stessa cartella e poi os.replace.

    Chi legge (il server MCP) vede sempre il file vecchio o quello nuovo, mai uno a metà.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # 0o600: solo il proprietario. Su Windows conta poco (decidono gli ACL della cartella utente)
    # O_BINARY (solo Windows): senza, i "\n" del PEM diventerebbero "\r\n"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600 if private else 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            # Windows: il file può essere aperto in lettura per un istante dal server MCP
            if attempt == 4:
                raise
            time.sleep(0.2)


def _minutes(settings: Settings, requested: int) -> int:
    if not 1 <= requested <= settings.jwt_max_ttl_minutes:
        sys.exit(
            f"Durata non valida: {requested} minuti. L'API accetta da 1 a "
            f"{settings.jwt_max_ttl_minutes} minuti (JWT_MAX_TTL_MINUTES)."
        )
    return requested


def _token(
    settings: Settings, sub: str, departments: list[str], clearance: str, minutes: int
) -> str:
    try:
        return issue_token(
            load_private_key(_resolve(settings.jwt_private_key_file)),
            sub=sub,
            departments=departments,
            clearance=clearance,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            ttl_s=_minutes(settings, minutes) * 60,
        )
    except ValueError as exc:
        sys.exit(f"Token non emesso: {exc}")


def _expiry(minutes: int) -> str:
    return datetime.fromtimestamp(time.time() + minutes * 60).strftime("%d/%m/%Y %H:%M")


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def cmd_chiavi(settings: Settings, force: bool) -> None:
    private_path = _resolve(settings.jwt_private_key_file)
    public_path = _resolve(settings.jwt_public_key_file)
    if private_path.exists() and not force:
        sys.exit(
            f"{private_path} esiste già. Per rigenerare le chiavi usa --forza: i token emessi "
            "smetteranno di valere e rag-api andrà riavviata."
        )
    key = generate_private_key()
    _write(private_path, private_key_pem(key), private=True)
    _write(public_path, public_key_pem(key))
    log.info("Chiave privata: %s (solo su questo PC, mai in git né in un container)", private_path)
    log.info("Chiave pubblica: %s (montata in sola lettura in rag-api)", public_path)
    if force:
        log.info("Chiavi rigenerate: riavvia rag-api ed emetti di nuovo il token del server MCP.")


def cmd_mcp(settings: Settings, minutes: int) -> None:
    identity = McpIdentity()
    token = _token(
        settings,
        identity.mcp_user_id,
        _csv(identity.mcp_user_departments),
        identity.mcp_user_clearance,
        minutes,
    )
    # 0o644 e non 0o600: il file va letto anche dall'utente del container (uid 10001), che non è
    # il proprietario. La protezione è la cartella secrets/, esclusa da git e dalle immagini.
    _write(MCP_TOKEN_FILE, token.encode("ascii"))
    log.info(
        "Token del server MCP in %s: utente %s, reparti %s, livello %s, valido fino al %s",
        MCP_TOKEN_FILE,
        identity.mcp_user_id,
        identity.mcp_user_departments,
        identity.mcp_user_clearance,
        _expiry(minutes),
    )


def cmd_token(settings: Settings, args: argparse.Namespace) -> None:
    token = _token(settings, args.sub, _csv(args.reparti), args.livello, args.durata_min)
    if args.out:
        _write(_resolve(Path(args.out)), token.encode("ascii"), private=True)
        log.info("Token scritto in %s, valido fino al %s", args.out, _expiry(args.durata_min))
    else:
        # stdout: si può usare in una variabile della shell. In byte, perché su Windows il testo
        # finirebbe con "\r\n" e Git Bash lascerebbe il "\r" nella variabile (400 dall'API)
        sys.stdout.buffer.write(token.encode("ascii") + b"\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chiavi e token JWT di Bussola")
    sub = parser.add_subparsers(dest="comando", required=True)

    chiavi = sub.add_parser("chiavi", help="genera la coppia di chiavi RSA in secrets/")
    chiavi.add_argument("--forza", action="store_true", help="sovrascrive le chiavi esistenti")

    mcp = sub.add_parser("mcp", help="token del server MCP in secrets/mcp/mcp_token.jwt")
    mcp.add_argument("--durata-min", type=int, default=MCP_DEFAULT_MINUTES)

    token = sub.add_parser("token", help="token per un utente qualsiasi")
    token.add_argument("--sub", required=True, help="identificativo utente, es. mario.rossi")
    token.add_argument("--reparti", default="", help="separati da virgola, es. qualita,it")
    token.add_argument("--livello", required=True, choices=["pubblico", "interno", "riservato"])
    token.add_argument("--durata-min", type=int, default=15)
    token.add_argument("--out", help="scrive il token in un file invece di stamparlo")

    args = parser.parse_args()
    settings = get_settings()
    if args.comando == "chiavi":
        cmd_chiavi(settings, args.forza)
    elif args.comando == "mcp":
        cmd_mcp(settings, args.durata_min)
    else:
        cmd_token(settings, args)


if __name__ == "__main__":
    main()
