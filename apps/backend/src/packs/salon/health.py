"""Pack health checks Calendar read/write access and timezone; template approval is
checked by the platform."""

from core.errors import PermanentError, TransientError
from core.pack import HealthIssue, PackContext
from packs.salon.booking import calendar


def check(ctx: PackContext) -> list[HealthIssue]:
    cal = calendar(ctx)
    try:
        cal.check_access()
    except PermanentError, TransientError:
        return [HealthIssue("calendar_unavailable", "No se puede acceder al calendario.", "🔴")]
    try:
        cal.check_write_access()
    except PermanentError:
        return [
            HealthIssue(
                "calendar_read_only",
                "El calendario no tiene permiso de escritura para la cuenta de servicio.",
                "🔴",
            )
        ]
    except TransientError:
        return [HealthIssue("calendar_unavailable", "No se puede acceder al calendario.", "🔴")]
    cal_tz = cal.calendar_timezone()
    if cal_tz and cal_tz != ctx.tenant.timezone.key:
        return [
            HealthIssue(
                "calendar_timezone_mismatch",
                "La zona horaria del calendario no coincide con la configurada para el negocio.",
                "🟡",
            )
        ]
    return []
