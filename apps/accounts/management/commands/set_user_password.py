"""Set a known password for one account, from the server.

    python manage.py set_user_password kaamfaltu52@gmail.com

Server access is required, nothing is emailed, and the password is typed at a
hidden prompt (never on the command line, where it would live in the shell
history). Use it when a person cannot get through the reset flow and needs to be
unblocked now; they can change it again from their profile.
"""
import getpass
import sys

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q


class Command(BaseCommand):
    help = ("Set a new password for the one account matching an email or username. "
            "Prompts twice; never prints the password.")
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("identity", help="Email or username of the account.")
        parser.add_argument("--password", default=None,
                            help="Prefer the hidden prompt; this option is for scripts only.")

    def handle(self, *args, **options):
        User = get_user_model()
        identity = options["identity"].strip()
        accounts = list(User.objects.filter(
            Q(username__iexact=identity) | Q(email__iexact=identity)).order_by("pk")[:5])
        if not accounts:
            raise CommandError(f"No account matches {identity!r}.")
        if len(accounts) > 1:
            listing = ", ".join(f"#{a.pk} {a.username} <{a.email}>" for a in accounts)
            raise CommandError(
                f"{len(accounts)} accounts match {identity!r} ({listing}); "
                "use the exact username of the one to change.")
        account = accounts[0]

        password = options["password"]
        if password is None:
            if not sys.stdin.isatty():
                raise CommandError(
                    "No terminal for a hidden prompt. Use manage.py shell for automation.")
            password = getpass.getpass("New password: ")
            if password != getpass.getpass("Repeat it: "):
                raise CommandError("The two passwords did not match; nothing was changed.")
        if not password:
            raise CommandError("An empty password is not allowed; nothing was changed.")
        try:
            validate_password(password, account)
        except ValidationError as error:
            raise CommandError("That password is rejected: " + " ".join(error.messages))

        account.set_password(password)
        account.save()
        account.refresh_from_db()
        if not account.check_password(password):
            raise CommandError("The password did not verify after saving; check the database.")

        self.stdout.write(self.style.SUCCESS(
            f"Password changed for #{account.pk} {account.username} <{account.email}>. "
            "It works on the sign-in form now; the person can change it from their profile."))
        if not account.is_active:
            self.stdout.write(self.style.WARNING(
                "This account is deactivated, so sign-in is still refused. "
                "Re-activate it from Students/Teachers."))
        if not account.has_usable_password():
            self.stdout.write(self.style.ERROR(
                "The account reports no usable password after saving; check the settings."))
