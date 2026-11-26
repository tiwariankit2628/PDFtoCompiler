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
            self._print_manual_setup(secret, options["username"], verify=options["verify"])
        else:
            self.stdout.write(self.style.SUCCESS("Founder access revoked. Existing accounts and roles were not changed."))

    # ------------------------------------------------------------------ setup
    def _issuer(self):
        return (getattr(settings, "PLATFORM_NAME", "PARIKSHARA") or "PARIKSHARA").strip()

    def _print_manual_setup(self, secret, username, *, verify=False):
        issuer = self._issuer()
        grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        label = quote(f"{issuer}:{username}")
        uri = (f"otpauth://totp/{label}?secret={secret}"
               f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30")
        write = self.stdout.write

        write(self.style.WARNING(
            "Authenticator setup for this account. Shown once - treat it like a password."))
        write("")
        write("  Choose \"Enter a setup key\" (not \"Scan QR code\") in your authenticator app:")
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
