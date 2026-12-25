# scripts/backup.py
"""Backup del database di Bussola, con prova di ripristino (Fase 6.5). Gira sull'host.

Uso, dalla radice del repository (postgres acceso, in sviluppo o in staging):
    uv run python scripts/backup.py backup        # nuovo backup, tiene gli ultimi BACKUP_DA_TENERE
    uv run python scripts/backup.py prova         # ripristina l'ultimo in un database temporaneo
    uv run python scripts/backup.py giornaliero   # conservazione dell'audit, backup e prova

- backup: pg_dump del solo database "bussola" in BACKUP_DIR (predefinita: ~/bussola-backup), più un
  file .json con impronta SHA-256 e numero di righe. Con BACKUP_COPIA_DIR salva una seconda copia.
- prova: ripristina in "bussola_restore_test", confronta le righe con quelle del backup, prova una
  ricerca vettoriale e cancella il database temporaneo. I dati veri non vengono toccati.
- giornaliero: è il comando pianificato da scripts/pianifica_backup.ps1. La conservazione dell'audit
  gira per prima, così le domande scadute non finiscono nel backup nuovo.

Un backup contiene in chiaro anche i documenti riservati e le domande degli utenti: per questo
BACKUP_DIR non può stare dentro il repository. Ripristino vero: docs/runbook.md.
"""

import argparse
import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("backup")

ROOT = Path(__file__).resolve().parents[1]
BASE = ["docker", "compose", "-f", "docker-compose.yml"]
STAGING = [*BASE, "-f", "docker-compose.staging.yml"]
DB_PROVA = "bussola_restore_test"
TABELLE = ("documents", "rag_chunks", "query_log")
# La pulizia tocca solo i file con questo nome: altri .dump nella cartella restano dove sono
NOME = re.compile(r"bussola_\d{8}_\d{6}\.dump")
TIMEOUT_S = 600


class BackupError(Exception):
    """Errore previsto: finisce nel log con un messaggio chiaro, senza traceback."""


class BackupSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )

    backup_dir: Path = Path.home() / "bussola-backup"
    backup_copia_dir: Path | None = None
    backup_da_tenere: int = Field(default=14, ge=1)
    postgres_user: str = "bussola"
    postgres_db: str = "bussola"

    @field_validator("backup_copia_dir", mode="before")
    @classmethod
    def _vuota_vuol_dire_nessuna_copia(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("backup_dir", "backup_copia_dir")
    @classmethod
    def _fuori_dal_repository(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        if not value.is_absolute():
            raise ValueError("serve un percorso assoluto, es. C:/Users/nome/bussola-backup")
        if value.resolve().is_relative_to(ROOT):
            raise ValueError("i backup contengono dati riservati: mai dentro il repository")
        return value


# --- comandi nel container -----------------------------------------------------------------------
def esegui(
    comando: list[str], *, stdin: IO[bytes] | None = None, stdout: IO[bytes] | None = None
) -> bytes:
    """Lancia un comando dalla radice del repository; BackupError se fallisce."""
    try:
        done = subprocess.run(
            comando,
            cwd=ROOT,
            stdin=stdin or subprocess.DEVNULL,
            stdout=stdout or subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_S,
            check=False,
            # Windows, attività pianificata: nessuna finestra nera che si apre e si chiude
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        raise BackupError("comando docker non trovato: Docker Desktop è installato?") from None
    except subprocess.TimeoutExpired:
        raise BackupError(f"nessuna risposta da Docker entro {TIMEOUT_S} secondi") from None
    if done.returncode != 0:
        errore = done.stderr.decode("utf-8", errors="replace").strip()[-600:]
        raise BackupError(f"comando fallito (codice {done.returncode}): {errore}")
    return done.stdout or b""


def nel_container(*comando: str, **flussi: Any) -> bytes:
    return esegui([*BASE, "exec", "-T", "postgres", *comando], **flussi)


def psql(s: BackupSettings, db: str, *istruzioni: str) -> str:
    opzioni = [parte for sql in istruzioni for parte in ("-c", sql)]
    comando = ["psql", "-U", s.postgres_user, "-d", db, "-v", "ON_ERROR_STOP=1", "-qAt", *opzioni]
    return nel_container(*comando).decode("utf-8").strip()


def conteggi(s: BackupSettings, db: str) -> dict[str, int]:
    valori = psql(s, db, "SELECT " + ", ".join(f"(SELECT count(*) FROM {t})" for t in TABELLE))
    return dict(zip(TABELLE, map(int, valori.split("|")), strict=True))


def controlla_postgres(s: BackupSettings) -> None:
    try:
        psql(s, s.postgres_db, "SELECT 1")
    except BackupError as exc:
        raise BackupError(
            f"Postgres non risponde: avvia Docker Desktop e lo stack di Bussola. Dettaglio: {exc}"
        ) from None


# --- file ----------------------------------------------------------------------------------------
def impronta(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def elenco(cartella: Path) -> list[Path]:
    """I backup della cartella, dal più vecchio al più recente (la data è nel nome)."""
    if not cartella.is_dir():
        return []
    return sorted(p for p in cartella.iterdir() if NOME.fullmatch(p.name))


def elimina_vecchi(cartella: Path, da_tenere: int) -> None:
    for vecchio in elenco(cartella)[:-da_tenere]:
        vecchio.unlink()
        vecchio.with_suffix(".json").unlink(missing_ok=True)
        log.info("Eliminato il backup più vecchio: %s", vecchio.name)


def copia(dump: Path, cartella: Path, da_tenere: int) -> None:
    """Seconda copia (es. un altro disco), confrontata con l'originale."""
    # la cartella deve esistere già: se il disco non è collegato non va creata altrove
    if not cartella.is_dir():
        raise BackupError(f"seconda copia non fatta: {cartella} non esiste o non è collegata")
    parziale = cartella / f"{dump.name}.parziale"
    try:
        shutil.copyfile(dump, parziale)
        if impronta(parziale) != impronta(dump):
            raise BackupError(f"seconda copia diversa dall'originale in {cartella}")
        parziale.replace(cartella / dump.name)
        shutil.copyfile(dump.with_suffix(".json"), (cartella / dump.name).with_suffix(".json"))
    except OSError as exc:
        raise BackupError(f"seconda copia non riuscita in {cartella}: {exc.strerror}") from None
    finally:
        parziale.unlink(missing_ok=True)
    elimina_vecchi(cartella, da_tenere)
    log.info("Seconda copia in %s", cartella)


# --- operazioni ----------------------------------------------------------------------------------
def backup(s: BackupSettings) -> Path:
    controlla_postgres(s)
    righe = conteggi(s, s.postgres_db)
    if not righe["documents"] or not righe["rag_chunks"]:
        # giorno dopo giorno, i backup di un indice vuoto prenderebbero il posto di quelli buoni
        raise BackupError("l'indice è vuoto: backup non creato (vedi docs/runbook.md)")
    s.backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    dump = s.backup_dir / f"bussola_{datetime.now():%Y%m%d_%H%M%S}.dump"
    parziale = dump.with_name(f"{dump.name}.parziale")
    try:
        with parziale.open("wb") as f:
            nel_container("pg_dump", "-U", s.postgres_user, "-Fc", s.postgres_db, stdout=f)
        # pg_restore -l rilegge l'indice dell'archivio: un file troncato qui viene scoperto
        with parziale.open("rb") as f:
            indice = nel_container("pg_restore", "-l", stdin=f).decode("utf-8")
        mancanti = [t for t in TABELLE if f"TABLE DATA public {t} " not in indice]
        if mancanti:
            raise BackupError(f"backup incompleto, mancano: {', '.join(mancanti)}")
        parziale.replace(dump)  # solo ora prende il nome definitivo
    finally:
        parziale.unlink(missing_ok=True)
    scheda = {"sha256": impronta(dump), "righe": righe}
    dump.with_suffix(".json").write_text(json.dumps(scheda, indent=2) + "\n", encoding="utf-8")
    log.info("Backup in %s (%d KB, %s)", dump, dump.stat().st_size // 1024, righe)
    elimina_vecchi(s.backup_dir, s.backup_da_tenere)
    if s.backup_copia_dir is not None:
        copia(dump, s.backup_copia_dir, s.backup_da_tenere)
    return dump


def confronta(attese: dict[str, int], trovate: dict[str, int]) -> list[str]:
    """Differenze tra le righe contate prima del dump e quelle ripristinate."""
    problemi = [
        f"{t}: attese {attese[t]}, trovate {trovate[t]}"
        for t in ("documents", "rag_chunks")
        if trovate[t] != attese[t]
    ]
    # tra il conteggio e il dump può arrivare qualche domanda: di più va bene, di meno no
    if trovate["query_log"] < attese["query_log"]:
        problemi.append(f"query_log: attese {attese['query_log']}, trovate {trovate['query_log']}")
    return problemi


def prova(s: BackupSettings, dump: Path | None = None) -> None:
    controlla_postgres(s)
    if dump is None:
        disponibili = elenco(s.backup_dir)
        if not disponibili:
            raise BackupError(f"nessun backup in {s.backup_dir}: lancia prima il comando backup")
        dump = disponibili[-1]
    try:
        scheda = json.loads(dump.with_suffix(".json").read_text(encoding="utf-8"))
        intatto = impronta(dump) == scheda["sha256"]
    except (OSError, ValueError, KeyError) as exc:
        raise BackupError(f"backup o scheda .json non leggibile per {dump}: {exc}") from None
    if not intatto:
        raise BackupError(f"{dump.name} è cambiato dopo la creazione (impronta diversa)")

    elimina = f"DROP DATABASE IF EXISTS {DB_PROVA} WITH (FORCE)"
    try:
        psql(
            s,
            "postgres",
            elimina,
            f"CREATE DATABASE {DB_PROVA} TEMPLATE template0",
            # per qualche secondo contiene dati riservati: nessun altro ruolo può collegarsi
            f"REVOKE ALL ON DATABASE {DB_PROVA} FROM PUBLIC",
        )
        with dump.open("rb") as f:
            nel_container(
                *("pg_restore", "-U", s.postgres_user, "-d", DB_PROVA),
                *("--exit-on-error", "--single-transaction"),
                stdin=f,
            )
        trovate = conteggi(s, DB_PROVA)
        problemi = confronta(scheda["righe"], trovate)
        # i vettori devono essere utilizzabili, non solo presenti
        vicino = "SELECT embedding FROM rag_chunks LIMIT 1"
        ricerca = f"SELECT 1 FROM rag_chunks ORDER BY embedding <=> ({vicino}) LIMIT 1"
        if psql(s, DB_PROVA, ricerca) != "1":
            problemi.append("la ricerca vettoriale non restituisce risultati")
        if problemi:
            raise BackupError(f"ripristino di {dump.name} non corretto: {'; '.join(problemi)}")
    finally:
        psql(s, "postgres", elimina)
    log.info("Ripristino provato con %s: %s. Database temporaneo cancellato", dump.name, trovate)


def giornaliero(s: BackupSettings) -> None:
    """Conservazione dell'audit, backup, prova. Se la prima fallisce il backup si fa comunque."""
    controlla_postgres(s)
    errore: BackupError | None = None
    try:
        # --no-deps: senza, "run" potrebbe ricreare postgres con la configurazione dell'altro
        # profilo. I file dello staging vanno bene in entrambi i casi (stesso progetto).
        esegui([*STAGING, "run", "--rm", "-T", "--no-deps", "audit-job"])
        log.info("Conservazione dell'audit eseguita")
    except BackupError as exc:
        errore = exc
        log.error("Conservazione dell'audit non riuscita: %s", exc)
    try:
        backup(s)
    except BackupError as exc:
        errore = exc
        log.error("Backup: %s", exc)
    prova(s)
    if errore is not None:
        raise BackupError("completato con errori: vedi le righe precedenti")


# --- avvio ---------------------------------------------------------------------------------------
def configura_log(cartella: Path) -> None:
    """Log su file, letto dopo un'esecuzione pianificata, e sul terminale quando c'è."""
    cartella.mkdir(parents=True, exist_ok=True, mode=0o700)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            cartella / "backup.log", maxBytes=500_000, backupCount=1, encoding="utf-8"
        )
    ]
    if sys.stderr is not None:  # None con pythonw.exe (attività pianificata)
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level="INFO", format="%(asctime)s %(levelname)s %(message)s", handlers=handlers, force=True
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backup del database di Bussola")
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("backup", help="crea un backup e cancella i più vecchi")
    cmd_prova = sub.add_parser("prova", help="ripristina un backup in un database temporaneo")
    cmd_prova.add_argument("--file", type=Path, help="backup da provare (predefinito: l'ultimo)")
    sub.add_parser("giornaliero", help="conservazione dell'audit, backup e prova")
    args = parser.parse_args()

    settings = BackupSettings()
    configura_log(settings.backup_dir)
    try:
        if args.comando == "backup":
            backup(settings)
        elif args.comando == "prova":
            prova(settings, args.file)
        else:
            giornaliero(settings)
    except BackupError as exc:
        log.error("%s", exc)
        sys.exit(1)
    except Exception:
        # con l'attività pianificata non c'è un terminale: senza questa riga l'errore si perde
        log.exception("Errore imprevisto")
        sys.exit(1)


if __name__ == "__main__":
    main()
