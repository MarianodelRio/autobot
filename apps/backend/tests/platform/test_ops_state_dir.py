"""Without `OPS_STATE_DIR`, runtime state goes to `<repo>/var/state/ops` (git-ignored), never
to an untracked directory next to the code."""

import os
from pathlib import Path

import pytest
from django.conf import settings

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.skipif("OPS_STATE_DIR" in os.environ, reason="OPS_STATE_DIR is set explicitly")
def test_default_ops_state_dir_is_under_var() -> None:
    assert settings.OPS_STATE_DIR == REPO_ROOT / "var" / "state" / "ops"
