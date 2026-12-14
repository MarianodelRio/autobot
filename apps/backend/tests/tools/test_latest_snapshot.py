"""Which snapshot `server-migrate.sh` restores on the new machine."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "deploy/scripts/latest_snapshot.py"


def run(text: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=text,
        capture_output=True,
        text=True,
        check=False,
    )


def snapshot(short_id: str, time: str, *paths: str) -> dict[str, Any]:
    return {"short_id": short_id, "time": time, "paths": list(paths), "hostname": "vm"}


def test_picks_the_newest_across_path_groups() -> None:
    """`restic snapshots --latest 1` gives one snapshot per host and set of paths, the
    oldest group first; backup.sh adds optional paths as they appear."""
    result = run(
        json.dumps(
            [
                snapshot("0ld00000", "2026-11-26T03:00:00.123456789Z", "a"),
                snapshot("new00000", "2026-12-14T10:00:00.123456789Z", "a", "b"),
                snapshot("mid00000", "2026-12-01T10:00:00Z", "c"),
            ]
        )
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["new00000", "2026-12-14T10:00:00.123456789Z"]


def test_compares_instants_not_text() -> None:
    """Restic writes local time with its offset: 01:30+02:00 is before 00:00Z."""
    result = run(
        json.dumps(
            [
                snapshot("later000", "2026-12-14T00:00:00Z"),
                snapshot("earlier0", "2026-12-14T01:30:00+02:00"),
            ]
        )
    )
    assert result.stdout.split()[0] == "later000"


@pytest.mark.parametrize("text", ["", "[]", "null", "{}", "not json", '[{"short_id": "x"}]'])
def test_fails_without_a_usable_snapshot(text: str) -> None:
    result = run(text)
    assert result.returncode == 1
    assert result.stdout == ""
    assert "snapshot" in result.stderr
    assert "Traceback" not in result.stderr


def test_refuses_a_snapshot_older_than_the_backup_just_made() -> None:
    text = json.dumps([snapshot("old00000", "2026-12-14T10:00:00.5Z")])
    assert run(text, "2026-12-14T10:00:00Z").returncode == 0
    result = run(text, "2026-12-14T10:00:01Z")
    assert result.returncode == 1
    assert result.stdout == ""
    assert "older" in result.stderr


def test_server_migrate_uses_it() -> None:
    script = (ROOT / "deploy/scripts/server-migrate.sh").read_text()
    assert 'latest_snapshot.py "$started_at"' in script
    assert "[0]" not in script
