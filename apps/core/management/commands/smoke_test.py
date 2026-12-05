"""Post-deploy smoke test: the ten things that must work after an update.

Run it on the server right after `deploy.sh`, or from any machine against the
live URL:

    python manage.py smoke_test
    python manage.py smoke_test --url https://parikshara.example

Exit code 1 means "the release is not healthy": do not walk away from it.
"""
import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse


class Command(BaseCommand):
    help = "Check the boring but fatal things: database, migrations, static, mail, payments, pages."

    def add_arguments(self, parser):
        parser.add_argument("--url", help="Also probe a running site over HTTP (for example https://site)")
        parser.add_argument("--timeout", type=int, default=15)

    def handle(self, *args, **options):
        self.failures = []
        self.warnings = []

        def check(ok, message, *, warn=False):
            if ok:
                self.stdout.write(self.style.SUCCESS(f"  ok    {message}"))
            elif warn:
                self.warnings.append(message)
                self.stdout.write(self.style.WARNING(f"  warn  {message}"))
            else:
                self.failures.append(message)
                self.stdout.write(self.style.ERROR(f"  FAIL  {message}"))

        self.stdout.write("Database")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            check(True, "connection works")
        except Exception as error:  # noqa: BLE001 - report the type only
            check(False, f"database unreachable ({type(error).__name__})")

        if not self.failures:
            try:
                executor = MigrationExecutor(connection)
                pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
            except Exception as error:  # noqa: BLE001
                pending = []
                check(False, f"migration state unreadable ({type(error).__name__})")
            check(not pending, f"no pending migrations ({len(pending)} waiting)")

        self.stdout.write("Configuration")
        check(not settings.DEBUG,
              "DEBUG is on - only acceptable on a local sandbox" if settings.DEBUG else "DEBUG is off",
              warn=True)
        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip()
        parts = urlsplit(base) if base else None
        check(bool(parts and parts.scheme == "https" and parts.hostname),
              "PUBLIC_BASE_URL is a bare https origin")
        check(bool([host for host in settings.ALLOWED_HOSTS if host and host != "*"]),
              "ALLOWED_HOSTS is set and not wildcard")
        cookies_secure = bool(settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE)
        check(cookies_secure,
              "session and CSRF cookies are HTTPS-only" if cookies_secure
              else "session/CSRF cookies are not HTTPS-only (expected only with DEBUG on)",
              warn=True)
        check(bool(getattr(settings, "FOUNDER_TOTP_ENCRYPTION_KEY", "")),
              "founder TOTP key is present (independent backup kept)")
        check(settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")
              and bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD),
              "SMTP login and app password are present", warn=True)

        self.stdout.write("Files")
        static_root = str(settings.STATIC_ROOT)
        manifest = os.path.join(static_root, "staticfiles.json")
        check(os.path.isdir(static_root), f"static root exists ({static_root})", warn=settings.DEBUG)
        if not settings.DEBUG:
            check(os.path.isfile(manifest), "collected static manifest exists (run collectstatic)")
        for label, path in (("public media", settings.MEDIA_ROOT),
                            ("private media", getattr(settings, "PRIVATE_PRACTICE_ROOT", ""))):
            if not path:
                continue
            writable = os.path.isdir(path) and os.access(path, os.W_OK)
            check(writable, f"{label} directory is writable ({path})", warn=True)

        self.stdout.write("Payments")
        from apps.payments.gateway import gateway_ready
        check(not settings.ALLOW_TEST_PAYMENT_CREDITS or settings.DEBUG,
              "test-mode credits are not enabled in production", warn=True)
        self.stdout.write(f"  info  checkout gate: {'open' if gateway_ready() else 'closed'}")
        self.stdout.write(f"  info  webhook gate : "
                          f"{'open' if gateway_ready(require_webhook=True) else 'closed'}")

        self.stdout.write("Pages")
        client = Client()
        for label, url in (("home", reverse("core:home")),
                           ("healthz", reverse("healthz")),
                           ("pricing", reverse("payments:plans")),
                           ("login", reverse("accounts:login"))):
            try:
                response = client.get(url, follow=True)
                expected = 200
                check(response.status_code == expected, f"{label} answers {response.status_code} ({url})")
            except Exception as error:  # noqa: BLE001
                check(False, f"{label} raised {type(error).__name__} ({url})")

        if options["url"]:
            self.stdout.write(f"Live probe: {options['url']}")
            for path in ("/healthz/", "/"):
                url = options["url"].rstrip("/") + path
                try:
                    request = urllib.request.Request(url, headers={"User-Agent": "parikshara-smoke"})
                    with urllib.request.urlopen(request, timeout=options["timeout"]) as response:
                        status = response.status
                        body = response.read(2000).decode("utf-8", "replace")
                    if path == "/healthz/":
                        healthy = status == 200 and json.loads(body or "{}").get("status") == "ok"
                        check(healthy, f"live {path} reports ok")
                    else:
                        check(status == 200, f"live {path} answers {status}")
                except (urllib.error.URLError, ValueError, TimeoutError) as error:
                    check(False, f"live {path} unreachable ({type(error).__name__})")

        self.stdout.write("")
        if self.failures:
            self.stdout.write(self.style.ERROR(f"{len(self.failures)} failure(s), "
                                               f"{len(self.warnings)} warning(s)"))
            self.stdout.write("Do not call this release healthy. Roll back or fix before students use it.")
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(f"Smoke test passed ({len(self.warnings)} warning(s))."))
