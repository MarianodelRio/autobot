#!/usr/bin/env python3
"""CI: decide qué jobs pesados de `ci.yml` (`test`, `panel`, `deploy-smoke`) necesita
este commit. Lo ejecuta el job `changes`; lo explica `docs/procedimientos/despliegue.md`.

- En un pull request, según los ficheros que cambian frente a su base: un cambio que solo
  toca `.factory/` o los `.md` de la raíz no pasa `test`, uno que no toca `apps/panel/`
  no pasa `panel`, etc. Las reglas están en `clasificar`.
- En un push a `main` que viene de integrar un PR, si el árbol del commit es idéntico al
  de la cabeza del PR y el CI de esa cabeza terminó en verde, no repite ninguno: ya se
  pasaron sobre ese mismo código. Si no (push directo, PR no actualizado con `main`, CI del
  PR sin terminar en verde), decide como en un PR, frente al commit anterior.
- Ante cualquier duda (sin base, error de git o de la API) los pasa todos.

Solo usa la biblioteca estándar, `git` y `gh`. Con `--clasificar`, lee rutas por la
entrada estándar e imprime el resultado en JSON, sin git ni red (para los tests).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

JOBS = ("backend", "panel", "deploy")
TODOS = dict.fromkeys(JOBS, True)
NINGUNO = dict.fromkeys(JOBS, False)

# Ficheros que no lee ningún test del backend (cambiar uno no necesita `test`).
_SIN_TEST_PREFIJOS = (".factory/", ".claude/", ".agents/", "apps/panel/")
_CON_TEST_EXCEPCIONES = {"apps/panel/openapi.json"}
_DEPLOY_PREFIJOS = ("deploy/", "apps/backend/", ".github/")
_DEPLOY_EXACTOS = {"apps/panel/Dockerfile", "apps/panel/Caddyfile"}


def _necesita_test(ruta: str) -> bool:
    if ruta in _CON_TEST_EXCEPCIONES:
        return True
    if ruta.startswith(_SIN_TEST_PREFIJOS):
        return False
    # Los .md de la raíz (AGENTS.md, CLAUDE.md, README.md); los de docs/ sí los leen tests.
    return not ("/" not in ruta and ruta.endswith(".md"))


def clasificar(rutas: list[str]) -> dict[str, bool]:
    """Qué jobs pesados necesitan estas rutas (desde la raíz del repo)."""
    if ".github/workflows/ci.yml" in rutas:
        return dict(TODOS)
    return {
        "backend": any(_necesita_test(r) for r in rutas),
        "panel": any(r.startswith("apps/panel/") for r in rutas),
        "deploy": any(r.startswith(_DEPLOY_PREFIJOS) or r in _DEPLOY_EXACTOS for r in rutas),
    }


def _salida(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def _cambiados(base: str) -> list[str]:
    return [r for r in _salida("git", "diff", "--name-only", base, "HEAD").splitlines() if r]


def _gh(ruta: str) -> object:
    return json.loads(_salida("gh", "api", ruta))


def _ci_del_pr_reutilizable(repo: str, sha: str) -> str | None:
    """Número del PR integrado en `sha` cuyo CI en verde vale para este commit, o None."""
    prs = _gh(f"repos/{repo}/commits/{sha}/pulls")
    assert isinstance(prs, list)
    pr = next((p for p in prs if p.get("merge_commit_sha") == sha), None)
    if pr is None:
        return None
    cabeza = pr["head"]["sha"]
    commit = _gh(f"repos/{repo}/git/commits/{cabeza}")
    assert isinstance(commit, dict)
    if commit["tree"]["sha"] != _salida("git", "rev-parse", "HEAD^{tree}"):
        return None
    runs = _gh(
        f"repos/{repo}/actions/workflows/ci.yml/runs"
        f"?head_sha={cabeza}&event=pull_request&status=success&per_page=1"
    )
    assert isinstance(runs, dict)
    return str(pr["number"]) if runs.get("total_count", 0) > 0 else None


def decidir() -> tuple[dict[str, bool], str]:
    evento = os.environ.get("GITHUB_EVENT_NAME", "")
    if evento == "pull_request":
        base = os.environ.get("BASE_SHA", "")
        return clasificar(_cambiados(_salida("git", "merge-base", base, "HEAD"))), "PR"
    if evento == "push" and os.environ.get("GITHUB_REF") == "refs/heads/main":
        repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
        numero = _ci_del_pr_reutilizable(repo, sha)
        if numero is not None:
            return dict(NINGUNO), f"mismo árbol que el PR #{numero}, con su CI en verde"
        antes = os.environ.get("BEFORE_SHA", "")
        if not antes.strip("0"):
            return dict(TODOS), "push sin commit anterior"
        return clasificar(_cambiados(antes)), f"sin CI del PR reutilizable, frente a {antes[:7]}"
    return dict(TODOS), f"evento {evento or 'desconocido'}"


def main() -> None:
    if sys.argv[1:] == ["--clasificar"]:
        print(json.dumps(clasificar([r for r in sys.stdin.read().splitlines() if r])))
        return
    try:
        jobs, motivo = decidir()
    except (subprocess.CalledProcessError, KeyError, AssertionError, ValueError) as exc:
        jobs, motivo = dict(TODOS), f"no se pudo decidir ({type(exc).__name__}): todos"
    print(f"{motivo}: " + ", ".join(f"{j}={'sí' if v else 'no'}" for j, v in jobs.items()))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as salida:
        for job, valor in jobs.items():
            salida.write(f"{job}={'true' if valor else 'false'}\n")


if __name__ == "__main__":
    main()
