"""Añade un segundo parámetro a `purge_platform_history` (SECURITY DEFINER,
ADR-002/ADR-009) para purgar también `owner_change_request` terminal (CHG-10.7, F10):
no lleva RLS (ADR-035), pero `fp_app` solo tiene INSERT/SELECT sobre ella
(`autobot/db/grants.py`), así que la purga no puede hacerse desde `retention.cleanup()`
con el rol de la aplicación; igual que `audit_event`/`ops_alert`, se purga dentro de la
función, que ya corre con los privilegios de quien la creó y para la que `fp_app` solo
tiene EXECUTE. El cutoff lo calcula `retention.cleanup()` a partir de su propio `now`
(nunca el `now()` del servidor, para que un `now` inyectado en tests sea determinista);
`least(..., now() - interval '7 days')` es solo la misma salvaguarda que ya tenía
`cutoff` contra un valor como `'infinity'`.
`owner_dialog_state` no tiene esa restricción (`fp_app` sí puede borrarla) y sigue
purgándose en `retention.cleanup()` como el resto de tablas de la plataforma."""

from typing import Any

from django.db import migrations

from autobot.db import grants as db_grants

OLD_SIGNATURE = "purge_platform_history(timestamptz)"
NEW_SIGNATURE = "purge_platform_history(timestamptz, timestamptz)"

OLD_FUNCTION = (
    f"DROP FUNCTION {NEW_SIGNATURE}",
    """
CREATE FUNCTION purge_platform_history(cutoff timestamptz) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    DELETE FROM ops_alert WHERE resolved_at < least(cutoff, now() - interval '1 year');
    DELETE FROM audit_event WHERE at < least(cutoff, now() - interval '1 year');
$$
""",
)

NEW_FUNCTION = (
    f"DROP FUNCTION {OLD_SIGNATURE}",
    """
CREATE FUNCTION purge_platform_history(cutoff timestamptz, owner_change_cutoff timestamptz)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
    DELETE FROM ops_alert WHERE resolved_at < least(cutoff, now() - interval '1 year');
    DELETE FROM audit_event WHERE at < least(cutoff, now() - interval '1 year');
    DELETE FROM owner_change_request
        WHERE status IN ('done', 'failed')
          AND processed_at < least(owner_change_cutoff, now() - interval '7 days');
$$
""",
)


def apply_grants(apps: Any, schema_editor: Any) -> None:
    db_grants.apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0044_owner_dialog_state"),
    ]

    operations = [
        migrations.RunSQL(sql=NEW_FUNCTION, reverse_sql=OLD_FUNCTION),
        migrations.RunPython(apply_grants, migrations.RunPython.noop),
    ]
