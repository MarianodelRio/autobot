"""Qué tests del backend pasar para el cambio de esta rama.

`make test-afectados` lo usa en cada worktree (es el `test` de `[checks]` en
`.factory/config.toml`): en local se pasan solo los tests afectados por el cambio, y la
suite entera la pasa la CI del PR (`docs/desarrollo/tests.md`). Es una heurística: puede
dejarse algún test fuera, y para eso está la CI.

El cambio son los ficheros que difieren de la base (`git merge-base HEAD origin/main`),
con lo que aún no está confirmado y los ficheros nuevos sin seguimiento. Para cada uno:

- un fichero común a toda la suite (`conftest.py`, `pyproject.toml`, `uv.lock`,
  `config/`, migraciones, `apps.py`, `urls.py`, permisos de la BD, `tests/fixtures/`):
  toda la suite;
- un módulo Python: los tests que lo importan, directamente o a través de un solo módulo
  intermedio de `src/`; los de `tests/` (helpers) no cuentan como intermedios;
- otro fichero dentro de un paquete de `src/` (plantillas, YAML): como un cambio en todos
  los módulos de ese paquete;
- cualquier otro fichero (`docs/`, `deploy/`, `Makefile`, workflows): los tests cuyo
  código cita su nombre o su carpeta.

Si la rama no contiene origin/main, avisa por stderr de cuántos commits va por detrás: lo
que ya está en main no se ve hasta integrarlo, elija lo que elija. No hace `git fetch`.

`python -m tests.helpers.afectados`, desde `apps/backend` y con `PYTHONPATH=src`,
imprime las rutas de los tests (relativas a `apps/backend`), `TODAS` o nada. Con el
argumento `panel` imprime `panel` si el cambio toca `apps/panel/` (hay que pasar vitest).
"""

import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

import grimp

RAIZ_REPO = Path(__file__).resolve().parents[4]
BACKEND = RAIZ_REPO / "apps" / "backend"
PAQUETES = ("autobot", "config", "core", "integrations", "packs", "tools", "tests")
TODAS = "TODAS"
REGISTRO_PACKS = "packs.registry"

# Ficheros que afectan a toda la suite. Se comparan con la ruta desde la raíz del repo.
_COMUNES_EXACTOS = {"apps/backend/pyproject.toml", "apps/backend/uv.lock"}
_COMUNES_PREFIJOS = (
    "apps/backend/src/config/",
    "apps/backend/src/autobot/db/",
    "apps/backend/tests/fixtures/",
    "deploy/postgres/",
)
_COMUNES_NOMBRES = {"conftest.py", "apps.py", "urls.py"}


def _git(*args: str, raiz: Path = RAIZ_REPO) -> list[str]:
    salida = subprocess.run(
        ["git", *args], cwd=raiz, check=True, capture_output=True, text=True
    ).stdout
    return [linea for linea in salida.splitlines() if linea]


def ficheros_cambiados() -> list[str] | None:
    """Rutas (desde la raíz del repo) que difieren de la base; None si no hay base."""
    for rama in ("origin/main", "main"):
        try:
            base = _git("merge-base", "HEAD", rama)[0]
        except subprocess.CalledProcessError, IndexError:
            continue
        return sorted(
            set(_git("diff", "--name-only", base))
            | set(_git("ls-files", "--others", "--exclude-standard"))
        )
    return None


def es_comun(ruta: str) -> bool:
    partes = PurePosixPath(ruta)
    return (
        ruta in _COMUNES_EXACTOS
        or ruta.startswith(_COMUNES_PREFIJOS)
        or (ruta.startswith("apps/backend/") and partes.name in _COMUNES_NOMBRES)
        or (ruta.startswith("apps/backend/") and "migrations" in partes.parts)
    )


def _es_test(modulo: str) -> bool:
    return modulo.startswith("tests.") and modulo.rsplit(".", 1)[-1].startswith("test_")


def _ruta_test(modulo: str) -> str:
    return modulo.replace(".", "/") + ".py"


def _modulo_de(ruta: str, grafo: grimp.ImportGraph) -> set[str]:
    """Módulos del grafo que representa `ruta` (desde apps/backend/src o apps/backend)."""
    relativa = PurePosixPath(ruta).relative_to("apps/backend")
    if relativa.parts[0] == "src":
        relativa = relativa.relative_to("src")
    partes = list(relativa.with_suffix("").parts) if relativa.suffix == ".py" else []
    if partes and partes[-1] == "__init__":
        partes.pop()
    if partes and ".".join(partes) in grafo.modules:
        return {".".join(partes)}
    # Fichero que no es un módulo, o módulo borrado: su paquete más cercano, entero.
    carpeta = list(relativa.parent.parts)
    while carpeta and ".".join(carpeta) not in grafo.modules:
        carpeta.pop()
    if not carpeta:
        return set()
    paquete = ".".join(carpeta)
    return {m for m in grafo.modules if m == paquete or m.startswith(paquete + ".")}


def tests_que_importan(
    modulos: Iterable[str], grafo: grimp.ImportGraph, intermedios: int = 1
) -> set[str]:
    """Tests que importan `modulos` con `intermedios` de src/ como mucho entre medias."""
    encontrados: set[str] = set()
    # (módulo, intermedios de src/ que quedan): los módulos de tests/ no gastan saltos.
    pendientes = [(m, intermedios) for m in modulos]
    vistos: dict[str, int] = {}
    while pendientes:
        modulo, saltos = pendientes.pop()
        if _es_test(modulo):
            encontrados.add(modulo)
        for importador in grafo.find_modules_that_directly_import(modulo):
            restantes = saltos if importador.startswith("tests.") else saltos - 1
            if restantes < 0 or vistos.get(importador, -1) >= restantes:
                if _es_test(importador):
                    encontrados.add(importador)
                continue
            vistos[importador] = restantes
            pendientes.append((importador, restantes))
    return encontrados


def tests_que_citan(ruta: str, codigo: dict[str, str]) -> set[str]:
    """Tests cuyo código cita el nombre del fichero o su carpeta (`deploy/scripts`)."""
    camino = PurePosixPath(ruta)
    citas = {camino.name, str(camino)}
    if len(camino.parts) > 2:
        citas.add(str(camino.parent))
    elif len(camino.parts) == 2:
        citas |= {f'"{camino.parts[0]}"', f"{camino.parts[0]}/"}
    return {m for m, texto in codigo.items() if any(c in texto for c in citas)}


def seleccionar(cambiados: list[str]) -> str | set[str]:
    if any(es_comun(ruta) for ruta in cambiados):
        return TODAS
    sys.path[:0] = [str(BACKEND / "src"), str(BACKEND)]
    grafo = grimp.build_graph(*PAQUETES, cache_dir=None)
    codigo = {
        m: (BACKEND / _ruta_test(m)).read_text(encoding="utf-8")
        for m in grafo.modules
        if _es_test(m)
    }
    seleccion: set[str] = set()
    if any(ruta.startswith("apps/backend/src/packs/") for ruta in cambiados):
        seleccion |= tests_que_importan({REGISTRO_PACKS}, grafo, intermedios=0)
    for ruta in cambiados:
        if ruta.startswith("apps/backend/src/") or ruta.startswith("apps/backend/tests/"):
            seleccion |= tests_que_importan(_modulo_de(ruta, grafo), grafo)
        else:
            seleccion |= tests_que_citan(ruta, codigo)
    return {_ruta_test(m) for m in seleccion if (BACKEND / _ruta_test(m)).is_file()}


def commits_por_detras(raiz: Path = RAIZ_REPO) -> int | None:
    """Commits de origin/main que HEAD no contiene; None si no hay origin/main."""
    try:
        _git("rev-parse", "--verify", "--quiet", "origin/main^{commit}", raiz=raiz)
    except subprocess.CalledProcessError:
        return None
    contenida = subprocess.run(
        ["git", "merge-base", "--is-ancestor", "origin/main", "HEAD"], cwd=raiz, check=False
    )
    if contenida.returncode == 0:
        return 0
    return int(_git("rev-list", "--count", "HEAD..origin/main", raiz=raiz)[0])


def avisar_si_atrasada(raiz: Path = RAIZ_REPO) -> None:
    detras = commits_por_detras(raiz)
    if detras:
        print(
            f"test-afectados: la rama va {detras} commits por detrás de origin/main; "
            "integra origin/main antes de verificar",
            file=sys.stderr,
        )


def toca_panel(cambiados: list[str] | None) -> bool:
    """Si hay que pasar los tests del panel; sin base con la que comparar, sí."""
    return cambiados is None or any(ruta.startswith("apps/panel/") for ruta in cambiados)


def main() -> None:
    if sys.argv[1:] == ["panel"]:
        if toca_panel(ficheros_cambiados()):
            print("panel")
        return
    avisar_si_atrasada()
    cambiados = ficheros_cambiados()
    seleccion = TODAS if cambiados is None else seleccionar(cambiados)
    print(seleccion if isinstance(seleccion, str) else " ".join(sorted(seleccion)))


if __name__ == "__main__":
    main()
