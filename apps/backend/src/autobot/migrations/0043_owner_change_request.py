"""`owner_change_request`: peticiones de cambio acotado (aplicar o revertir) encoladas
por `worker-inbound` (`fp_app`) para que `worker-owner` (`fp_owner`) las ejecute sobre
`tenancy.store` (ADR-035). Sin RLS por diseño, como `owner_event` y `owner_bounded_change`."""

import uuid
from typing import Any

import django.db.models.deletion
from django.db import migrations, models

from autobot.db import grants as db_grants


def apply_grants(apps: Any, schema_editor: Any) -> None:
    db_grants.apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0042_owner_bounded_change"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerChangeRequest",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[("apply", "Apply"), ("revert", "Revert")], max_length=8
                    ),
                ),
                ("pack", models.CharField(blank=True, db_default="", default="", max_length=32)),
                ("action", models.CharField(blank=True, db_default="", default="", max_length=64)),
                ("target", models.CharField(blank=True, db_default="", default="", max_length=64)),
                ("date", models.DateField(blank=True, null=True)),
                ("reason", models.TextField(blank=True, db_default="", default="")),
                (
                    "special_id",
                    models.CharField(blank=True, db_default="", default="", max_length=64),
                ),
                ("dataset", models.CharField(blank=True, db_default="", default="", max_length=64)),
                ("path", models.CharField(blank=True, db_default="", default="", max_length=200)),
                ("content", models.TextField(blank=True, db_default="", default="")),
                (
                    "status",
                    models.CharField(
                        choices=[("pending", "Pending"), ("done", "Done"), ("failed", "Failed")],
                        db_default="pending",
                        default="pending",
                        max_length=8,
                    ),
                ),
                ("error", models.TextField(blank=True, db_default="", default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("processed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "bounded_change",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="autobot.ownerboundedchange",
                    ),
                ),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="autobot.tenant",
                    ),
                ),
            ],
            options={
                "db_table": "owner_change_request",
            },
        ),
        migrations.AddIndex(
            model_name="ownerchangerequest",
            index=models.Index(fields=["tenant", "created_at"], name="ocr_tenant_created_idx"),
        ),
        migrations.AddIndex(
            model_name="ownerchangerequest",
            index=models.Index(
                condition=models.Q(("status", "pending")),
                fields=["tenant", "created_at"],
                name="ocr_pending_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="ownerchangerequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("date__isnull", False),
                        ("kind", "apply"),
                        models.Q(("pack", ""), _negated=True),
                        models.Q(("action", ""), _negated=True),
                        models.Q(("special_id", ""), _negated=True),
                        models.Q(("dataset", ""), _negated=True),
                        models.Q(("path", ""), _negated=True),
                    ),
                    models.Q(("bounded_change__isnull", False), ("kind", "revert")),
                    _connector="OR",
                ),
                name="ocr_kind_fields_chk",
            ),
        ),
        migrations.RunPython(apply_grants, migrations.RunPython.noop),
    ]
