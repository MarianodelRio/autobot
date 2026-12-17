"""`mcp_token`: tokens de operador del MCP de solo lectura (ADR-034)."""

import uuid
from typing import Any

import django.utils.timezone
from django.db import migrations, models

from autobot.db import grants as db_grants


def apply_grants(apps: Any, schema_editor: Any) -> None:
    db_grants.apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0040_indices_barridos_y_casos"),
    ]

    operations = [
        migrations.CreateModel(
            name="McpToken",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("name", models.CharField(max_length=80)),
                ("token_hash", models.CharField(max_length=64, unique=True)),
                ("user_id", models.IntegerField()),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("expires_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"db_table": "mcp_token"},
        ),
        migrations.RunPython(apply_grants, migrations.RunPython.noop),
    ]
