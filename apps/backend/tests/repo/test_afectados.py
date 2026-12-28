"""La selección de `make test-afectados` (`tests/helpers/afectados.py`)."""

import subprocess
from pathlib import Path

import pytest

from tests.helpers import afectados


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un repo git vacío con un commit inicial, sin remoto."""
    for variable, valor in {
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }.items():
        monkeypatch.setenv(variable, valor)
    _git(tmp_path, "init", "--quiet", "--initial-branch=main")
    _commit(tmp_path, "inicial")
    return tmp_path


def _git(raiz: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=raiz, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(raiz: Path, mensaje: str) -> str:
    _git(raiz, "commit", "--quiet", "--allow-empty", "-m", mensaje)
    return _git(raiz, "rev-parse", "HEAD")


def test_un_cambio_en_un_pack_selecciona_los_tests_transversales() -> None:
    # test_forms → packs.registry → packs.bus.pack → packs.bus.config: dos intermedios.
    seleccion = afectados.seleccionar(["apps/backend/src/packs/bus/config.py"])

    assert isinstance(seleccion, set)
    assert "tests/platform/panel/test_forms.py" in seleccion
    assert "tests/packs/bus/test_pack.py" in seleccion


def test_los_transversales_solo_entran_con_un_cambio_en_packs() -> None:
    seleccion = afectados.seleccionar(["apps/backend/src/core/text.py"])

    assert isinstance(seleccion, set)
    assert "tests/platform/panel/test_forms.py" not in seleccion


def test_una_rama_atrasada_avisa(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(repo, "switch", "--quiet", "-c", "rama")
    _git(repo, "switch", "--quiet", "main")
    _commit(repo, "uno en main")
    _git(repo, "update-ref", "refs/remotes/origin/main", _commit(repo, "dos en main"))
    _git(repo, "switch", "--quiet", "rama")

    assert afectados.commits_por_detras(repo) == 2
    afectados.avisar_si_atrasada(repo)
    assert capsys.readouterr().err == (
        "test-afectados: la rama va 2 commits por detrás de origin/main; "
        "integra origin/main antes de verificar\n"
    )


def test_una_rama_al_dia_no_avisa(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _commit(repo, "en la rama")

    assert afectados.commits_por_detras(repo) == 0
    afectados.avisar_si_atrasada(repo)
    assert capsys.readouterr().err == ""


def test_sin_origin_main_no_falla(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert afectados.commits_por_detras(repo) is None
    afectados.avisar_si_atrasada(repo)
    assert capsys.readouterr().err == ""


def test_vitest_solo_si_cambia_el_panel_o_no_hay_base() -> None:
    assert afectados.toca_panel(["README.md", "apps/panel/src/main.tsx"])
    assert not afectados.toca_panel(["apps/backend/src/core/texto.py", "docs/index.md"])
    assert afectados.toca_panel(None)
