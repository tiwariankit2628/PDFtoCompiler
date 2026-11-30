"""Create local demo accounts with **random** passwords.

Every password is generated at run time and printed once, so no fixed
credential ever exists in the source tree (a leaked repository cannot hand
someone an admin login). The command refuses to run with DEBUG=False.
"""
import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from apps.accounts.models import User

ACCOUNTS = (
    ("admin", {
        "email": "admin@cbtplatform.local", "first_name": "System",
        "last_name": "Administrator", "role": User.Roles.SUPER_ADMIN,
        "is_staff": True, "is_superuser": True, "is_verified": True,
    }),
    ("teacher", {
        "email": "teacher@cbtplatform.local", "first_name": "Instructor",
        "last_name": "Sharma", "role": User.Roles.TEACHER,
        "institute_name": "Apex Science Academy", "is_staff": True,
        "is_verified": True,
    }),
    ("student", {
        "email": "student@cbtplatform.local", "first_name": "Aarav",
        "last_name": "Patel", "role": User.Roles.STUDENT,
        "target_exam": "JEE Advanced", "is_verified": True,
    }),
)


class Command(BaseCommand):
    help = ("Seeds local demo accounts (Super Admin, Teacher, Student) with random "
            "passwords, printed once. Refuses to run when DEBUG is off.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--password", default=None,
            help="Use this password for the demo accounts instead of a random one. "
                 "Local development only; never pass it on a shared shell history.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "Demo accounts cannot be seeded with DEBUG=False. Create a real "
                "founder account with 'manage.py createsuperuser' instead. "
                "No accounts were changed.")
        fixed = options.get("password")
        if fixed and len(fixed) < 12:
            raise CommandError("Use a password of at least 12 characters.")
        created_any = False
        for username, defaults in ACCOUNTS:
            user, created = User.objects.get_or_create(username=username, defaults=defaults)
            if not created:
                self.stdout.write(f"{username}: already exists, password unchanged.")
                continue
            password = fixed or secrets.token_urlsafe(12)
            user.set_password(password)
            user.save()
            created_any = True
            self.stdout.write(self.style.SUCCESS(
                f"{username}: created with password {password} (shown once)"))
        if created_any:
            self.stdout.write(self.style.WARNING(
                "These accounts are for local development only. Change or delete "
                "them before the site is public."))
