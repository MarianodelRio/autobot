"""Los tests del panel validan contra una copia de los esquemas reales de cada pack
(`apps/panel/src/lib/esquemas-packs.fixture.json`): aquí se comprueba que sigue al día.
Sin BD. Se regenera ejecutando este módulo (ver `REGENERAR`)."""

import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    # Fuera de pytest no hay `pythonpath` ni Django configurado.
    sys.path.insert(0, str(Path(__file__).parents[2] / "src"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_dev")
    import django

    django.setup()

from autobot.panel.services import forms
from packs.registry import PACKS

FIXTURE = Path(__file__).parents[3] / "panel/src/lib/esquemas-packs.fixture.json"
REGENERAR = "uv run --directory apps/backend python -m tests.repo.test_fixture_esquemas_panel"


def _actual() -> str:
    packs = {
        name: {
            "document_schema": forms.document_schema(name),
            "ui_schema": forms.ui_schema(name),
            "pack_template": forms.pack_template(name),
            "template_blank_fields": forms.template_blank_fields(name),
        }
        for name in PACKS
    }
    return json.dumps(packs, indent=2, ensure_ascii=False, default=str) + "\n"


def test_el_fixture_de_esquemas_del_panel_esta_al_dia() -> None:
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == json.loads(_actual()), (
        "Los esquemas de los packs o del documento han cambiado y el fixture del panel no."
        f" Regenéralo con `{REGENERAR}` y pasa los tests del panel."
    )


if __name__ == "__main__":
    FIXTURE.write_text(_actual(), encoding="utf-8")
