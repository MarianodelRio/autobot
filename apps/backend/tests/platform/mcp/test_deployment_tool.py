"""AC-13: la herramienta `deployment`."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from autobot.mcp.tools import deployment
from autobot.tenancy.models import ConfigFollower
from tests.platform.mcp.conftest import McpClient, is_error, text_of

pytestmark = [pytest.mark.django_db(transaction=True, databases=["default", "owner"])]

RELEASE = "a" * 40
OLD = "b" * 40


def data_of(text: str) -> Any:
    return json.loads(text.splitlines()[3])


def container(service: str, sha: str) -> dict[str, Any]:
    return {
        "name": f"autobot-{service}-1",
        "service": service,
        "status": "running",
        "health": "healthy",
        "restart_count": 0,
        "exit_code": 0,
        "oom_killed": False,
        "started_at": timezone.now().isoformat(),
        "finished_at": None,
        "image": f"autobot:{sha}",
    }


@pytest.fixture
def seeded(tmp_path: Path, settings: Any) -> None:
    settings.OPS_STATE_DIR = tmp_path
    settings.RELEASE_SHA = RELEASE
    start = timezone.now() - timedelta(days=30)
    deploys = [
        {"sha": f"{n:040d}", "at": (start + timedelta(days=n)).isoformat()} for n in range(25)
    ]
    (tmp_path / "deploys.jsonl").write_text("".join(json.dumps(d) + "\n" for d in deploys))
    (tmp_path / "containers.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_at": timezone.now().isoformat(),
                "maintenance": None,
                "containers": [container("web", RELEASE), container("worker-inbound", OLD)],
            }
        )
    )
    now = timezone.now()
    ConfigFollower.objects.using("default").create(
        service="web", host="h1", pid=10, revision=1, started_at=now, seen_at=now
    )


def test_deployment(mcp: McpClient, seeded: None) -> None:
    response = mcp.call("deployment")
    assert not is_error(response)
    text = text_of(response)
    assert f"release {RELEASE[:12]}" in text.splitlines()[0]
    data = data_of(text)
    assert data["release"] == RELEASE
    assert [d["sha"] for d in data["deploys"]] == [f"{n:040d}" for n in range(24, 4, -1)]
    items = {item["service"]: item for item in data["containers"]["items"]}
    assert items["web"]["image_matches"] is True
    assert items["worker-inbound"]["image_matches"] is False
    migrations = {row["app"]: row["name"] for row in data["migrations"]}
    assert len(migrations) == len(data["migrations"])
    assert migrations["autobot"] >= "0041_mcp_token"
    assert {"auth", "sessions"} <= set(migrations)
    (process,) = data["config"]["processes"]
    assert (process["service"], process["revision"]) == ("web", 1)


def test_takes_no_arguments() -> None:
    assert deployment.TOOLS[0].arguments.model_fields == {}


def test_deployment_shows_version_tag_without_truncating(
    mcp: McpClient, tmp_path: Path, settings: Any
) -> None:
    tag = "v100.200.3000"
    settings.OPS_STATE_DIR = tmp_path
    settings.RELEASE_SHA = tag
    (tmp_path / "deploys.jsonl").write_text(
        json.dumps({"sha": tag, "at": timezone.now().isoformat(), "result": "deployed"}) + "\n"
    )
    (tmp_path / "containers.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_at": timezone.now().isoformat(),
                "maintenance": None,
                "containers": [container("web", tag)],
            }
        )
    )

    response = mcp.call("deployment")
    assert not is_error(response)
    text = text_of(response)
    assert f"release {tag} ·" in text.splitlines()[0]
    data = data_of(text)
    assert data["release"] == tag
    assert data["deploys"][0]["sha"] == tag
    items = {item["service"]: item for item in data["containers"]["items"]}
    assert items["web"]["image_matches"] is True
