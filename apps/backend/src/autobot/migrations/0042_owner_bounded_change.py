"""`owner_bounded_change`: registro de los cambios acotados que el dueño aplica desde
el bot sobre su propio dataset (CHG-7.3), para listarlos y revertirlos. Sin RLS, mismo
motivo que `tenant_dataset_version`."""

from typing import Any

import django.db.models.deletion
from django.db import migrations, models

from autobot.db import grants as db_grants


def apply_grants(apps: Any, schema_editor: Any) -> None:
    db_grants.apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0041_mcp_token"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerBoundedChange",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("pack", models.CharField(max_length=32)),
                ("action", models.CharField(max_length=64)),
                ("target", models.CharField(max_length=64)),
                ("date", models.DateField()),
                ("reason", models.TextField()),
                ("special_id", models.CharField(max_length=64)),
                ("dataset", models.CharField(max_length=64)),
                ("path", models.CharField(max_length=200)),
                ("dataset_version", models.IntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("reverted_at", models.DateTimeField(blank=True, null=True)),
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
                "db_table": "owner_bounded_change",
            },
        ),
        migrations.AddIndex(
            model_name="ownerboundedchange",
            index=models.Index(fields=["tenant", "date"], name="obc_tenant_date_idx"),
        ),
        migrations.AddConstraint(
            model_name="ownerboundedchange",
            constraint=models.UniqueConstraint(
                condition=models.Q(("reverted_at__isnull", True)),
                fields=("tenant", "pack", "special_id"),
                name="obc_active_uniq",
            ),
        ),
        migrations.RunPython(apply_grants, migrations.RunPython.noop),
    ]
