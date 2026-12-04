"""Explicit server-side founder enrollment/revocation; never changes a role."""
import sys
from urllib.parse import quote

import pyotp
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.accounts.models import User
from apps.core.founder_security import (FounderConfigurationError, encrypt_secret,
                                         founder_audit, founder_role_eligible, new_access_version)
from apps.core.models import FounderAccess
from apps.payments.services import lock_practice_user


class Command(BaseCommand):
    help = "Explicitly grant or revoke founder access for one existing super-administrator."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("grant", "revoke"))
        parser.add_argument("--username", required=True, help="Exact existing username, not an email address.")
        parser.add_argument("--confirm", action="store_true", help="Confirm this deliberate access change.")
        parser.add_argument(
            "--verify", action="store_true",
            help="Ask for one code from the authenticator app and confirm the seed before finishing.",
        )
        parser.add_argument(
            "--qr", metavar="PATH",
            help="Also save a scannable QR code PNG so the app can be linked without typing the seed.",
        )
        parser.add_argument("--no-ascii-qr", action="store_true",
                            help="Do not print the QR code in the terminal.")
        parser.add_argument("--no-tips", action="store_true",
                            help="Skip the closing hints when a wrapper script prints its own.")

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError("Nothing changed. Pass --confirm after verifying the username and environment.")
        try:
            initial = User.objects.get(username=options["username"])
        except User.DoesNotExist:
            raise CommandError("No account with that exact username exists. Nothing was changed.") from None

        secret = pyotp.random_base32() if options["action"] == "grant" else None
        try:
            encrypted = encrypt_secret(secret) if secret else ""
        except FounderConfigurationError:
            raise CommandError("Configure a valid, independent FOUNDER_TOTP_ENCRYPTION_KEY first; nothing changed.") from None

        with transaction.atomic():
            user = lock_practice_user(initial)
            access = FounderAccess.objects.select_for_update(no_key=connection.vendor == "postgresql").filter(user=user).first()
            if options["action"] == "grant":
                if not founder_role_eligible(user):
                    raise CommandError("Grant requires an active, email-eligible account with the SUPER_ADMIN role and a usable password. No role was changed.")
                if access and access.is_enabled:
                    raise CommandError(
                        "This account is already enrolled. To move it to a new phone or app, run "
                        "`founder_access revoke --username ... --confirm` and then grant again.")
                if not access:
                    access = FounderAccess(user=user)
                access.encrypted_totp_secret = encrypted
                access.is_enabled = True
                access.access_version = new_access_version()
                access.last_accepted_step = -1
                access.failed_attempts = 0
                access.locked_until = None
                access.save()
                founder_audit(None, "FOUNDER_ACCESS_GRANTED", f"Server operator enrolled account #{user.pk}; its existing role was not changed.")
            else:
                if not access or not access.is_enabled:
                    raise CommandError("No enabled founder access exists for that account. Nothing was changed.")
                access.is_enabled = False
                access.encrypted_totp_secret = ""
                access.access_version = new_access_version()
                access.failed_attempts = 0
                access.locked_until = None
                access.save(update_fields=["is_enabled", "encrypted_totp_secret", "access_version",
                                           "failed_attempts", "locked_until", "updated_at"])
                founder_audit(None, "FOUNDER_ACCESS_REVOKED", f"Server operator revoked founder access for account #{user.pk}.")

        if secret:
            self._print_manual_setup(secret, options["username"], verify=options["verify"],
                                     qr_path=options["qr"], ascii_qr=not options["no_ascii_qr"],
                                     tips=not options["no_tips"])
        else:
            self.stdout.write(self.style.SUCCESS("Founder access revoked. Existing accounts and roles were not changed."))

    # ------------------------------------------------------------------ setup
    def _issuer(self):
        return (getattr(settings, "PLATFORM_NAME", "PARIKSHARA") or "PARIKSHARA").strip()

    def _setup_uri(self, secret, username):
        issuer = self._issuer()
        label = quote(f"{issuer}:{username}")
        return (f"otpauth://totp/{label}?secret={secret}"
                f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30")

    def _print_qr(self, uri, qr_path=None, ascii_qr=True):
        """Link the app without typing: scannable code in the terminal and/or a PNG."""
        try:
            import segno
        except ImportError:
            self.stdout.write(self.style.WARNING(
                "  QR codes need the 'segno' package (installed with requirements.txt). "
                "Manual entry below still works."))
            return
        if qr_path:
            from pathlib import Path
            target = Path(qr_path).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            segno.make(uri, error="m").save(target, scale=7, border=2)
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS(f"  QR image saved: {target}"))
            self.stdout.write("  Open the image, scan it with the authenticator app, then delete the file.")
        if ascii_qr:
            self.stdout.write("")
            self.stdout.write("  Scan this with the authenticator app (Camera / + / Scan QR code):")
            self.stdout.write("")
            stream = getattr(self.stdout, "_out", None) or sys.stdout
            segno.make(uri, error="m").terminal(compact=True, out=stream)
            self.stdout.write("")

    def _print_manual_setup(self, secret, username, *, verify=False, qr_path=None, ascii_qr=True, tips=True):
        issuer = self._issuer()
        grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        uri = self._setup_uri(secret, username)
        write = self.stdout.write

        write(self.style.WARNING(
            "Authenticator setup for this account. Shown once - treat it like a password."))
        self._print_qr(uri, qr_path=qr_path, ascii_qr=ascii_qr)
        write("")
        write("  Prefer typing? Choose \"Enter a setup key\" in the app and use these values:")
        write("")
        write(f"    Account name : {username}")
        write(f"    Issuer       : {issuer}")
        write(f"    Secret key   : {grouped}")
        write("    Key type     : Time based (TOTP)")
        write("    Digits       : 6")
        write("    Period       : 30 seconds")
        write("    Algorithm    : SHA1")
        write("")
        write("  Or paste this link into an app that accepts a setup URI:")
        write(f"    {uri}")
        write("")
        write("  After adding it, sign in at /auth/login/, open /founder/ and enter")
        write("  the account password plus a fresh six-digit code. The role was not changed.")

        if not verify:
            if tips:
                write("")
                write("  Tip: run the same grant with --verify to confirm the seed before finishing.")
            return

        if not sys.stdin or not sys.stdin.isatty():
            write(self.style.WARNING(
                "  Skipped the code check: no interactive terminal. Confirm the code by signing in."))
            return
        code = input("  Enter the current 6-digit code to confirm (blank to skip): ").strip()
        if not code:
            write(self.style.WARNING("  No code entered; enrollment is active but unconfirmed."))
            return
        expected = pyotp.TOTP(secret, digits=6, interval=30).now()
        if code == expected:
            write(self.style.SUCCESS("  Code accepted. The authenticator is set up correctly."))
        else:
            write(self.style.ERROR(
                "  That code does not match. Check the secret, digits, period and the phone clock, "
                "then use /founder/ to try again."))
