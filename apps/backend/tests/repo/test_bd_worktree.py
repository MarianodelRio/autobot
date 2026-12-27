"""La base de test de cada worker de xdist (`pytest -n`) y la de siempre sin xdist."""

from pathlib import Path

import pytest

from tests.helpers.bd_worktree import nombre_bd_base, nombre_bd_test


def test_sin_xdist_es_la_base_de_siempre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    (tmp_path / ".git").mkdir()
    assert nombre_bd_test("autobot", tmp_path) == "test_autobot"


def test_cada_worker_tiene_su_base(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw3")
    assert nombre_bd_test("autobot", tmp_path) == "test_autobot_gw3"


def test_en_un_worktree_el_worker_va_tras_el_sufijo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".git").write_text("gitdir: /otro/sitio\n")
    base = nombre_bd_base("autobot", tmp_path)
    assert base.startswith("test_autobot_") and len(base) == len("test_autobot_") + 8
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    assert nombre_bd_test("autobot", tmp_path) == f"{base}_gw0"
