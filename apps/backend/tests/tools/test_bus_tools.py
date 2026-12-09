"""Bus tools work on ignored directory exports, without a git repository."""

import shutil
from datetime import date
from pathlib import Path

import pytest

from tools.bus import formatear as bus_formatear
from tools.bus import revision as bus_revision
from tools.bus import validar as bus_validar

FICTICIOS = Path(__file__).parent.parent / "packs" / "bus" / "fixtures" / "horarios_ficticios"
SLUG = "negocio-ejemplo"
DATASET = Path("var") / "datos" / SLUG / "timetable"
ROW = "      18:00  18:20D  18:45C"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FICTICIOS, root / DATASET)
    return root


def change_time(repo: Path) -> None:
    line = repo / DATASET / "lineas/pozoluengo-riomayor.yaml"
    text = line.read_text(encoding="utf-8")
    assert ROW in text
    line.write_text(text.replace(ROW, ROW.replace("18:00", "18:05", 1), 1), encoding="utf-8")


@pytest.mark.parametrize("main", [bus_validar.main, bus_formatear.main])
def test_tenant_is_required_and_must_exist(
    main: object, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert callable(main)
    assert main([], repo_root=repo) == 2
    assert "NOMBRE=<nombre>" in capsys.readouterr().out
    assert main(["no-existe"], repo_root=repo) == 2
    assert "no tiene dataset de horarios" in capsys.readouterr().out
    for invalid in ("../fuera", "-x", f"{SLUG}\n"):
        assert main([invalid], repo_root=repo) == 2
        assert "slug de tenant inválido" in capsys.readouterr().out


def test_validate_ficticios_dataset(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert bus_validar.main([SLUG], repo_root=repo) == 0
    output = capsys.readouterr().out
    assert "Sin errores." in output and "AVISOS (" in output


def test_validate_broken_dataset(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = repo / DATASET / "lineas/pozoluengo-riomayor.yaml"
    text = line.read_text(encoding="utf-8")
    line.write_text(text.replace(ROW, ROW.replace("18:45", "17:45", 1), 1), encoding="utf-8")
    assert bus_validar.main([SLUG], repo_root=repo) == 1
    assert "ERRORES (" in capsys.readouterr().out


def test_format_ficticios_dataset_keeps_content(repo: Path) -> None:
    before = {
        path.relative_to(repo / DATASET): path.read_text()
        for path in (repo / DATASET).rglob("*")
        if path.is_file()
    }
    assert bus_formatear.main([SLUG], repo_root=repo) == 0
    after = {
        path.relative_to(repo / DATASET): path.read_text()
        for path in (repo / DATASET).rglob("*")
        if path.is_file()
    }
    assert before == after


def test_revision_compares_published_directory(repo: Path) -> None:
    shutil.copytree(repo / DATASET, repo / "var" / "datos" / SLUG / ".publicado/timetable")
    change_time(repo)
    assert bus_revision.main([SLUG, "--solo-html"], repo_root=repo) == 0
    html = (repo / "var" / "revision" / SLUG / "horarios.html").read_text(encoding="utf-8")
    assert "Versión: copia publicada" in html
    changes = html.split("Cambios desde la versión publicada")[1].split("<h2")[0]
    assert "18:00" in changes and "18:05" in changes


def test_revision_generates_ficticios_pdf(repo: Path) -> None:
    shutil.copytree(repo / DATASET, repo / "var" / "datos" / SLUG / ".publicado/timetable")
    change_time(repo)
    assert bus_revision.main([SLUG], repo_root=repo) == 0
    assert (repo / "var" / "revision" / SLUG / "horarios.pdf").read_bytes().startswith(b"%PDF")


ESPECIAL_PASADO = """\
nombre: Feria pasada
fechas:
  - 10/01/2026 - 11/01/2026
resto: habitual
lineas:
  pozoluengo-riomayor: sin_servicio
"""

ESPECIAL_VIGENTE = """\
nombre: Feria vigente
fechas:
  - 20/01/2027
resto: habitual
lineas:
  pozoluengo-riomayor: sin_servicio
"""


def test_validar_avisa_de_especial_con_todas_las_fechas_pasadas(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    especiales_dir = repo / DATASET / "especiales"
    especiales_dir.mkdir()
    (especiales_dir / "feria-pasada.yaml").write_text(ESPECIAL_PASADO, encoding="utf-8")

    assert bus_validar.main([SLUG], repo_root=repo, hoy=date(2027, 1, 15)) == 0
    assert "feria-pasada.yaml: todas sus fechas ya han pasado" in capsys.readouterr().out


def test_validar_no_avisa_de_especial_con_fecha_hoy_o_futura(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    especiales_dir = repo / DATASET / "especiales"
    especiales_dir.mkdir()
    (especiales_dir / "feria-vigente.yaml").write_text(ESPECIAL_VIGENTE, encoding="utf-8")

    # "hoy" cae exactamente en la fecha del especial: no ha pasado todavía.
    assert bus_validar.main([SLUG], repo_root=repo, hoy=date(2027, 1, 20)) == 0
    assert "ya han pasado" not in capsys.readouterr().out
