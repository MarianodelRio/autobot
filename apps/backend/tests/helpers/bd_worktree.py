"""Nombre de la base de datos de test de este checkout.

En el checkout principal (y en CI) es `test_<nombre>`, la que crea `init-roles.sh` con
`POSTGRES_TEST_DB`. En un worktree enlazado de git (cada tarea de la Software Factory va
en su worktree de Orca) lleva además un sufijo sacado de la ruta del worktree: así dos
tareas que pasan la suite a la vez contra el mismo PostgreSQL no comparten base. La crea
`make test-db` (el setup de `orca.yaml` lo ejecuta al crear el worktree) y la borra
`make test-db-drop`.

`python -m tests.helpers.bd_worktree`, desde `apps/backend`, imprime el nombre para la
base `autobot`: el Makefile lo usa, de modo que la regla vive solo aquí. Solo usa la
biblioteca estándar, para no cargar Django al calcularlo.
"""

import hashlib
import sys
from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parents[4]


def nombre_bd_test(nombre: str, raiz: Path = RAIZ_REPO) -> str:
    # En un worktree enlazado, `.git` es un fichero que apunta al repositorio principal.
    if (raiz / ".git").is_file():
        sufijo = hashlib.sha256(str(raiz).encode()).hexdigest()[:8]
        return f"test_{nombre}_{sufijo}"
    return f"test_{nombre}"


if __name__ == "__main__":
    print(nombre_bd_test(sys.argv[1] if len(sys.argv) > 1 else "autobot"))
