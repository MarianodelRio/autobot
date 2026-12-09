"""deploy/scripts/ci_cambios.py: qué jobs pesados de CI necesita cada cambio."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "deploy/scripts/ci_cambios.py"


def clasificar(*rutas: str) -> dict[str, bool]:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--clasificar"],
        input="\n".join(rutas),
        capture_output=True,
        text=True,
        check=True,
    )
    resultado: dict[str, bool] = json.loads(result.stdout)
    return resultado


@pytest.mark.parametrize(
    ("rutas", "esperado"),
    [
        # Los commits de swfactory y los .md de la raíz no pasan ningún job pesado.
        ((".factory/changes/CHG-9-x/approval.json",), (False, False, False)),
        (("AGENTS.md", "CLAUDE.md"), (False, False, False)),
        # docs/ sí: tests/repo/ y otros leen la documentación.
        (("docs/referencia/comandos.md",), (True, False, False)),
        (("apps/panel/src/main.tsx",), (False, True, False)),
        # openapi.json lo comprueba el job test contra el backend.
        (("apps/panel/openapi.json",), (True, True, False)),
        (("apps/panel/Dockerfile",), (False, True, True)),
        (("apps/backend/src/packs/bus/modelo.py",), (True, False, True)),
        (("deploy/scripts/deploy.sh",), (True, False, True)),
        ((".github/workflows/ci.yml",), (True, True, True)),
    ],
)
def test_clasifica_los_jobs_por_los_ficheros_cambiados(
    rutas: tuple[str, ...], esperado: tuple[bool, bool, bool]
) -> None:
    assert clasificar(*rutas) == dict(zip(("backend", "panel", "deploy"), esperado, strict=True))


def test_sin_ficheros_no_pasa_ningun_job_pesado() -> None:
    assert clasificar() == {"backend": False, "panel": False, "deploy": False}
