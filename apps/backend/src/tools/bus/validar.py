"""tools/bus/validar.py — make bus-validar NOMBRE=<nombre>.

Valida el dataset de horarios del tenant con `packs.bus.formato` e imprime
errores y avisos agrupados. Sale con código 1 si hay errores, 0 en caso
contrario. `formato.validar` no mira el reloj (C-02): esta herramienta recibe
`hoy` (por defecto la fecha local) para avisar de un especial ya pasado.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from packs.bus.formato import Resultado, validar
from tools._paths import REPO_ROOT
from tools.bus.tenant import dataset_from_argv


def _avisos_especiales_pasados(resultado: Resultado, hoy: date) -> list[str]:
    if resultado.modelo is None:
        return []
    avisos = []
    for eid, especial in sorted(resultado.modelo.especiales.items()):
        if especial.fechas and max(especial.fechas) < hoy:
            avisos.append(f"especiales/{eid}.yaml: todas sus fechas ya han pasado")
    return avisos


def main(
    argv: list[str] | None = None, repo_root: Path = REPO_ROOT, hoy: date | None = None
) -> int:
    directorio = dataset_from_argv(argv, "Uso: make bus-validar NOMBRE=<nombre>", repo_root)
    if isinstance(directorio, int):
        return directorio
    resultado = validar(directorio)
    avisos = resultado.avisos + _avisos_especiales_pasados(resultado, hoy or date.today())

    if resultado.errores:
        print(f"ERRORES ({len(resultado.errores)}):")
        for error in resultado.errores:
            print(f"  ✗ {error}")
    else:
        print("Sin errores.")

    if avisos:
        print(f"\nAVISOS ({len(avisos)}):")
        for aviso in avisos:
            print(f"  ⚠ {aviso}")

    return 1 if resultado.errores else 0


if __name__ == "__main__":
    sys.exit(main())
