# tests/test_backup.py
"""Script scripts/backup.py senza Docker: un finto container risponde ai comandi.

Il backup e il ripristino veri si provano con: uv run python scripts/backup.py giornaliero
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backup.py"
INDICE = "".join(f"1; 0 1 TABLE DATA public {t} bussola\n" for t in ("documents", "rag_chunks"))
INDICE += "2; 0 2 TABLE DATA public query_log bussola\n"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backup", SCRIPT)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(autouse=True)
def senza_variabili_della_macchina(monkeypatch: pytest.MonkeyPatch) -> None:
    """Il README fa eseguire "set -a; source .env": le variabili esportate non devono contare."""
    for nome in ("BACKUP_DIR", "BACKUP_COPIA_DIR", "BACKUP_DA_TENERE", "POSTGRES_USER"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.delenv("POSTGRES_DB", raising=False)


class FintoDocker:
    """Sostituisce esegui(): registra i comandi e restituisce ciò che direbbe il container."""

    def __init__(self, script: ModuleType) -> None:
        self.script = script
        self.comandi: list[list[str]] = []
        self.righe = {"bussola": "20|80|5", "bussola_restore_test": "20|80|5"}
        self.indice = INDICE
        self.guasti: set[str] = set()

    def __call__(self, comando: list[str], *, stdin: Any = None, stdout: Any = None) -> bytes:
        self.comandi.append(comando)
        for parola in self.guasti:
            if parola in comando:
                raise self.script.BackupError(f"guasto: {parola}")
        if "pg_dump" in comando:
            stdout.write(b"contenuto del dump")
            return b""
        if "pg_restore" in comando:
            return self.indice.encode() if "-l" in comando else b""
        if "psql" in comando:
            if "count(*)" in comando[-1]:
                return self.righe[comando[comando.index("-d") + 1]].encode()
            return b"1"
        return b""

    def sql(self) -> str:
        return "\n".join(" ".join(c) for c in self.comandi if "psql" in c)


@pytest.fixture
def docker(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> FintoDocker:
    finto = FintoDocker(script)
    monkeypatch.setattr(script, "esegui", finto)
    return finto


def impostazioni(script: ModuleType, cartella: Path, **valori: Any) -> Any:
    return script.BackupSettings(_env_file=None, backup_dir=cartella, **valori)


def vecchi_backup(cartella: Path, quanti: int) -> None:
    for giorno in range(1, quanti + 1):
        (cartella / f"bussola_202601{giorno:02d}_210000.dump").write_bytes(b"x")
        (cartella / f"bussola_202601{giorno:02d}_210000.json").write_text("{}", encoding="utf-8")


def test_backup_crea_file_e_scheda(script: ModuleType, docker: FintoDocker, tmp_path: Path) -> None:
    dump = script.backup(impostazioni(script, tmp_path))
    scheda = json.loads(dump.with_suffix(".json").read_text(encoding="utf-8"))
    assert scheda["righe"] == {"documents": 20, "rag_chunks": 80, "query_log": 5}
    assert scheda["sha256"] == script.impronta(dump)
    assert not list(tmp_path.glob("*.parziale"))


def test_si_tengono_solo_gli_ultimi_e_non_si_toccano_altri_file(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    vecchi_backup(tmp_path, 5)
    estraneo = tmp_path / "bussola_importante.dump"
    estraneo.write_bytes(b"x")
    dump = script.backup(impostazioni(script, tmp_path, backup_da_tenere=3))
    assert [p.name for p in script.elenco(tmp_path)] == [
        "bussola_20260104_210000.dump",
        "bussola_20260105_210000.dump",
        dump.name,
    ]
    assert len(list(tmp_path.glob("*.json"))) == 3
    assert estraneo.exists()


@pytest.mark.parametrize("righe", ["0|0|5", "20|0|5"])
def test_indice_vuoto_non_sostituisce_i_backup_buoni(
    script: ModuleType, docker: FintoDocker, tmp_path: Path, righe: str
) -> None:
    vecchi_backup(tmp_path, 3)
    docker.righe["bussola"] = righe
    with pytest.raises(script.BackupError, match="vuoto"):
        script.backup(impostazioni(script, tmp_path, backup_da_tenere=3))
    assert len(script.elenco(tmp_path)) == 3


@pytest.mark.parametrize("problema", ["pg_dump", "indice"])
def test_dump_fallito_o_incompleto_non_lascia_file(
    script: ModuleType, docker: FintoDocker, tmp_path: Path, problema: str
) -> None:
    if problema == "indice":
        docker.indice = INDICE.replace("query_log", "altro")
    else:
        docker.guasti.add("pg_dump")
    vecchi_backup(tmp_path, 2)
    with pytest.raises(script.BackupError):
        script.backup(impostazioni(script, tmp_path, backup_da_tenere=1))
    assert len(script.elenco(tmp_path)) == 2  # niente backup nuovo: i vecchi restano
    assert not list(tmp_path.glob("*.parziale"))


def test_seconda_copia(script: ModuleType, docker: FintoDocker, tmp_path: Path) -> None:
    locale, disco = tmp_path / "locale", tmp_path / "disco"
    disco.mkdir()
    dump = script.backup(impostazioni(script, locale, backup_copia_dir=disco))
    assert (disco / dump.name).read_bytes() == dump.read_bytes()
    assert (disco / dump.name).with_suffix(".json").exists()


def test_disco_della_copia_scollegato(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    """Il backup principale resta; l'errore si vede e la cartella non viene creata."""
    locale, disco = tmp_path / "locale", tmp_path / "scollegato"
    with pytest.raises(script.BackupError, match="seconda copia"):
        script.backup(impostazioni(script, locale, backup_copia_dir=disco))
    assert len(script.elenco(locale)) == 1
    assert not disco.exists()


def test_prova_riuscita_cancella_il_database_temporaneo(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    s = impostazioni(script, tmp_path)
    script.backup(s)
    docker.righe["bussola_restore_test"] = "20|80|7"  # domande arrivate durante il dump
    script.prova(s)
    assert "DROP DATABASE IF EXISTS bussola_restore_test" in " ".join(docker.comandi[-1])
    ripristino = next(c for c in docker.comandi if "pg_restore" in c and "-l" not in c)
    assert ripristino[ripristino.index("-d") + 1] == "bussola_restore_test"  # mai quello vero
    assert "REVOKE ALL ON DATABASE bussola_restore_test FROM PUBLIC" in docker.sql()


@pytest.mark.parametrize("righe", ["19|80|5", "20|79|5", "20|80|4"])
def test_prova_con_righe_mancanti(
    script: ModuleType, docker: FintoDocker, tmp_path: Path, righe: str
) -> None:
    s = impostazioni(script, tmp_path)
    script.backup(s)
    docker.righe["bussola_restore_test"] = righe
    with pytest.raises(script.BackupError, match="non corretto"):
        script.prova(s)
    assert "DROP DATABASE" in " ".join(docker.comandi[-1])


def test_prova_rifiuta_un_file_modificato(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    s = impostazioni(script, tmp_path)
    script.backup(s).write_bytes(b"alterato")
    with pytest.raises(script.BackupError, match="impronta"):
        script.prova(s)


def test_giornaliero_prima_l_audit_senza_toccare_postgres(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    script.giornaliero(impostazioni(script, tmp_path))
    audit = next(i for i, c in enumerate(docker.comandi) if "audit-job" in c)
    dump = next(i for i, c in enumerate(docker.comandi) if "pg_dump" in c)
    assert audit < dump  # le domande scadute non finiscono nel backup nuovo
    assert "--no-deps" in docker.comandi[audit]


def test_giornaliero_backup_anche_se_l_audit_fallisce(
    script: ModuleType, docker: FintoDocker, tmp_path: Path
) -> None:
    docker.guasti.add("audit-job")
    with pytest.raises(script.BackupError, match="con errori"):
        script.giornaliero(impostazioni(script, tmp_path))
    assert len(script.elenco(tmp_path)) == 1


def test_mai_dentro_il_repository_ne_percorsi_relativi(script: ModuleType) -> None:
    with pytest.raises(ValueError, match="mai dentro il repository"):
        impostazioni(script, script.ROOT / "backup")
    with pytest.raises(ValueError, match="percorso assoluto"):
        impostazioni(script, Path("backup"))


def test_seconda_copia_vuota_nel_env_vuol_dire_spenta(script: ModuleType, tmp_path: Path) -> None:
    assert impostazioni(script, tmp_path, backup_copia_dir="").backup_copia_dir is None


def test_log_senza_terminale(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Con pythonw.exe (attività pianificata) stderr non esiste: si scrive solo su file."""
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(script.logging, "basicConfig", lambda **kw: handlers.extend(kw["handlers"]))
    handlers: list[Any] = []
    script.configura_log(tmp_path)
    assert [type(h).__name__ for h in handlers] == ["RotatingFileHandler"]
    handlers[0].close()
