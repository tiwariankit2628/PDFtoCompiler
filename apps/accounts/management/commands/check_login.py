"""Read-only answer to "why can this person not sign in?".

Run it on the server with the address or username the student used:

    python manage.py check_login kaamfaltu52@gmail.com

Nothing is written, no password or hash is printed, and no mail is sent, so it
is safe to run against the live database while a person waits.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Q


class Command(BaseCommand):
    help = ("Explain why an account cannot sign in: prints its state and the one "
            "thing to fix. Read-only; never prints a password or hash.")
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("identity", help="The email or username typed on the sign-in form.")

    def handle(self, *args, **options):
        User = get_user_model()
        identity = options["identity"].strip()
        accounts = list(User.objects.filter(
            Q(username__iexact=identity) | Q(email__iexact=identity)).order_by("pk"))
        if not accounts:
            self.stdout.write(self.style.WARNING(
                f"No account matches {identity!r}. Check the spelling, or the person signed up "
                "with a different address."))
            return
        if len(accounts) > 1:
            self.stdout.write(self.style.WARNING(
                f"{len(accounts)} accounts match this address; the oldest one wins at sign-in. "
                "Consider merging or deactivating the extras."))

        for account in accounts:
            self.stdout.write("")
            self.stdout.write(f"Account #{account.pk}: {account.username} <{account.email}>")
            self.stdout.write(f"  active: {account.is_active}")
            self.stdout.write(f"  role: {account.get_role_display()}")
            self.stdout.write(f"  has a usable password: {account.has_usable_password()}")
            google = getattr(account, "google_identity", None)
            self.stdout.write(f"  Google linked: {bool(google)}")
            self.stdout.write(f"  email verified: {account.is_verified}"
                              f" (verification required: {account.verification_required})")
            last = (f"{account.last_login:%Y-%m-%d %H:%M}" if account.last_login
                    else "never")
            self.stdout.write(f"  joined: {account.date_joined:%Y-%m-%d %H:%M}, "
                              f"last sign-in: {last}")
            # Every save bumps updated_at, and a password reset saves the row.
            # A timestamp still equal to date_joined means no reset has been
            # saved on this account since it was created.
            self.stdout.write(f"  record last changed: {account.updated_at:%Y-%m-%d %H:%M}")
            if abs((account.updated_at - account.date_joined).total_seconds()) < 120:
                self.stdout.write(
                    "  (unchanged since sign-up: no password reset has been saved here yet)")
            self.stdout.write(f"  {self._verdict(account)}")

    def _verdict(self, account):
        """The single sentence that explains the sign-in result."""
        if not account.is_active:
            return self.style.ERROR(
                "Deactivated: sign-in is refused for this account. Re-activate it in "
                "Students/Teachers, or set is_active back to True.")
        if not account.has_usable_password():
            if getattr(account, "google_identity", None):
                return self.style.WARNING(
                    "Google-only: there is no password to type. Use 'Continue with Google', or "
                    "send a reset link so the person can set one (this release mails those "
                    "accounts; older ones did not).")
            return self.style.WARNING(
                "No usable password and no Google link: send a reset link; the confirm page "
                "will set the first password.")
        if not account.email:
            return self.style.ERROR("No email stored: reset links cannot be addressed to it.")
        return ("A password is set, so a failed sign-in is a wrong password, or a different "
                "address/username than this account holds. Use 'Forgot password?' to replace it.")
