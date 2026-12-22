"""`owner_dialog_state`: estado efímero de un diálogo guiado en el bot de dueños
(CHG-7, ADR-035). Sin RLS por diseño, como `owner_link` y `owner_event`."""

import uuid
from typing import Any

import django.db.models.deletion
from django.db import migrations, models

from autobot.db import grants as db_grants


def apply_grants(apps: Any, schema_editor: Any) -> None:
    db_grants.apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0043_owner_change_request"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerDialogState",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("chat_id", models.BigIntegerField(unique=True)),
                ("pack", models.CharField(max_length=32)),
                ("action_id", models.CharField(max_length=64)),
                ("step", models.SmallIntegerField(db_default=0, default=0)),
                ("collected", models.JSONField(db_default={}, default=dict)),
                ("expires_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "tenant",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="autobot.tenant",
                    ),
                ),
            ],
            options={
                "db_table": "owner_dialog_state",
            },
        ),
        migrations.AddIndex(
            model_name="ownerdialogstate",
            index=models.Index(fields=["expires_at"], name="owner_dialog_expires_idx"),
        ),
        migrations.RunPython(apply_grants, migrations.RunPython.noop),
    ]
