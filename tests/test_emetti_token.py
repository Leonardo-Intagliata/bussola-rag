# tests/test_emetti_token.py
"""Script scripts/emetti_token.py: il token su stdout si deve poter usare in TOKEN=$(...)."""

import argparse
import importlib.util
import io
import sys
from pathlib import Path

import pytest

from bussola.auth import generate_private_key, private_key_pem
from bussola.config import Settings

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "emetti_token.py"


def test_token_su_stdout_senza_ritorno_a_capo_di_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Su Windows stdout trasforma "\\n" in "\\r\\n" e Git Bash toglie solo "\\n": il "\\r"
    finirebbe nell'header Authorization e l'API risponderebbe 400."""
    spec = importlib.util.spec_from_file_location("emetti_token", SCRIPT)
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    private = tmp_path / "jwt_private.pem"
    private.write_bytes(private_key_pem(generate_private_key()))
    settings = Settings(_env_file=None, jwt_private_key_file=private)  # type: ignore[call-arg]
    args = argparse.Namespace(
        sub="mario.rossi", reparti="qualita", livello="interno", durata_min=5, out=None
    )

    grezzo = io.BytesIO()
    stdout_windows = io.TextIOWrapper(grezzo, encoding="utf-8", newline="\r\n")
    monkeypatch.setattr(sys, "stdout", stdout_windows)
    script.cmd_token(settings, args)
    stdout_windows.flush()

    uscita = grezzo.getvalue()
    assert uscita.count(b".") == 2 and uscita.endswith(b"\n")
    assert b"\r" not in uscita
