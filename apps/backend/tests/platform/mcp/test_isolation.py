"""AC-05: quien no usa el MCP no lo carga, y si no carga, lo demás sigue."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from tests.platform.mcp.conftest import McpClient
from tests.platform.panel.conftest import HOST, get

ROOT = Path(__file__).parents[3]
CODE = """
import sys
sys.path.insert(0, "src")
import django
django.setup()
import config.urls
print(sorted(m for m in sys.modules if m.startswith("autobot.mcp")))
"""


def test_importing_the_urls_does_not_load_the_server_nor_the_tools() -> None:
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"}
    result = subprocess.run(
        [sys.executable, "-c", CODE], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    loaded = result.stdout.strip().splitlines()[-1]
    assert "autobot.mcp.entry" in loaded
    for module in ("server", "tools", "limits", "output"):
        assert f"autobot.mcp.{module}" not in loaded


@pytest.mark.django_db(transaction=True, databases=["default", "owner"])
def test_a_broken_server_only_takes_down_its_route(
    token: str, authed_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "autobot.mcp.server", None)
    assert McpClient(token).rpc("ping").status_code == 503
    assert McpClient(None).rpc("ping").status_code == 401
    assert get(authed_client, "mcp-tokens").status_code == 200
    response: Any = Client().get("/api/panel/auth/csrf", HTTP_HOST=HOST)
    assert response.status_code == 200
