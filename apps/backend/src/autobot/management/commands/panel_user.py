"""Manages the panel's single operator role: a `User` with `is_staff` and
a confirmed `TOTPDevice`. Run on the server with `make prod-manage TTY=1
CMD="panel_user create <usuario>"`."""

import getpass
import sys
from typing import Any

import qrcode  # type: ignore[import-untyped]
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django_otp.plugins.otp_totp.models import TOTPDevice  # type: ignore[import-untyped]

from autobot.mcp import tokens
from autobot.ops import audit

User = get_user_model()
DEVICE_NAME = "default"
ACTOR = "command:panel_user"


def revoke_sessions(user: AbstractUser) -> int:
    """Deletes every active session of `user`: after a new password or a new TOTP device,
    a session opened with the old credentials must not survive."""
    doomed = [
        session.session_key
        for session in Session.objects.using("owner").all()
        if session.get_decoded().get("_auth_user_id") == str(user.pk)
    ]
    Session.objects.using("owner").filter(session_key__in=doomed).delete()
    return len(doomed)


def revoked_details(sessions: int, mcp_tokens: int) -> dict[str, int]:
    details = {"sessions_revoked": sessions}
    if mcp_tokens:
        details["mcp_tokens_revoked"] = mcp_tokens
    return details


def read_new_password() -> str:
    while True:
        password = getpass.getpass("Contraseña: ")
        again = getpass.getpass("Repita la contraseña: ")
        if password != again:
            print("Las contraseñas no coinciden.", file=sys.stderr)
            continue
        try:
            validate_password(password)
        except ValidationError as error:
            print("\n".join(error.messages), file=sys.stderr)
            continue
        return password


def get_user(username: str) -> AbstractUser:
    user = User.objects.using("owner").filter(username=username).first()
    if user is None:
        raise CommandError("No existe ese usuario.")
    return user


class Command(BaseCommand):
    help = "Gestiona el usuario único del panel: alta, TOTP y contraseña."

    def add_arguments(self, parser: CommandParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)
        for name in ("create", "reset-totp", "set-password", "exists"):
            actions.add_parser(name).add_argument("username")

    def handle(self, *args: Any, **options: Any) -> None:
        username = options["username"]
        match options["action"]:
            case "create":
                self._create(username)
            case "reset-totp":
                self._reset_totp(username)
            case "set-password":
                self._set_password(username)
            case "exists":
                if not User.objects.using("owner").filter(username=username).exists():
                    raise CommandError("No existe ese usuario.")

    def _show_device_once(self, device: TOTPDevice) -> None:
        self.stdout.write(
            self.style.WARNING(
                "Guarde esta clave ahora: no se volverá a mostrar. "
                "Escanéela con una app de autenticación (Google Authenticator, Authy...)."
            )
        )
        self.stdout.write(device.config_url)
        code = qrcode.QRCode()
        code.add_data(device.config_url)
        # Raw sys.stdout: OutputWrapper.write() would add a newline after every
        # cell, since print_ascii writes one ASCII code at a time.
        code.print_ascii(out=sys.stdout)

    def _create(self, username: str) -> None:
        if User.objects.using("owner").filter(username=username).exists():
            raise CommandError("Ya existe ese usuario.")
        password = read_new_password()
        user = User.objects.db_manager("owner").create_user(
            username=username, password=password, is_staff=True
        )
        device = TOTPDevice.objects.using("owner").create(
            user=user, name=DEVICE_NAME, confirmed=True
        )
        audit.record(
            actor=ACTOR,
            action="panel_user.create",
            summary=f"Usuario del panel creado: {username}",
            target_type="user",
            target_id=str(user.pk),
        )
        self._show_device_once(device)

    def _reset_totp(self, username: str) -> None:
        user = get_user(username)
        TOTPDevice.objects.using("owner").filter(user=user).delete()
        device = TOTPDevice.objects.using("owner").create(
            user=user, name=DEVICE_NAME, confirmed=True
        )
        revoked = revoke_sessions(user)
        mcp_revoked = tokens.revoke_all(user.pk)
        audit.record(
            actor=ACTOR,
            action="panel_user.reset_totp",
            summary=f"TOTP del usuario del panel restablecido: {username}",
            target_type="user",
            target_id=str(user.pk),
            details=revoked_details(revoked, mcp_revoked),
        )
        self._show_device_once(device)

    def _set_password(self, username: str) -> None:
        user = get_user(username)
        user.set_password(read_new_password())
        user.save(using="owner", update_fields=["password"])
        revoked = revoke_sessions(user)
        mcp_revoked = tokens.revoke_all(user.pk)
        audit.record(
            actor=ACTOR,
            action="panel_user.set_password",
            summary=f"Contraseña del usuario del panel cambiada: {username}",
            target_type="user",
            target_id=str(user.pk),
            details=revoked_details(revoked, mcp_revoked),
        )
