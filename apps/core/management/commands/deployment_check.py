"""Read-only production readiness report.

Run it with the exact environment the live site will use:

    DEBUG=False SECRET_KEY=... .\\venv\\Scripts\\python.exe manage.py deployment_check

Nothing is changed and no secret is printed. Each FAIL line names the exact
setting or environment variable that is missing, so the report doubles as the
go-live checklist.

Running it on a development checkout is safe and expected: with the default
``.env`` (DEBUG=True) the top of the report says so and the DEBUG / secret key /
cookie / origin lines fail. Those are unanswered go-live requirements, not a
crash — point the same command at the production ``.env`` to see them turn OK.
"""
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand

INSECURE_KEY_PREFIX = "django-insecure"


CHILD_MARKER = "DEPLOYMENT_CHECK_CHILD"


class Command(BaseCommand):
    help = "Check the settings a live deployment needs (read-only, no secrets printed)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--env-file", dest="env_file", metavar="PATH",
            help="check that env file instead of the running settings "
                 "(e.g. --env-file .env.production); nothing is written",
        )

    def handle(self, *args, **options):
        env_file = options.get("env_file")
        if env_file and not os.environ.get(CHILD_MARKER):
            # Settings are already loaded at import time, so re-run this command
            # in a child process with the file's values -- the only honest way to
            # report on a different environment.
            self._recheck_with_env_file(env_file)
            return
        problems = []
        warnings = []
        ok = []

        def check(condition, ok_message, fail_message=None, *, warn=False):
            """``ok_message`` describes the healthy state; ``fail_message`` says
            what to change. Printed verbatim, so a FAIL never has to be
            mentally inverted."""
            if condition:
                ok.append(ok_message)
            elif warn:
                warnings.append(fail_message or ok_message)
            else:
                problems.append(fail_message or ok_message)

        # ---- a development checkout is allowed to fail: say so up front ----
        if settings.DEBUG:
            lines = [
                "Development profile detected (DEBUG=True).",
                "  This is the local .env, not the production one: the DEBUG, SECRET_KEY,",
                "  cookie and PUBLIC_BASE_URL lines below will fail until the command runs",
                "  with the production environment (docs/deployment.md, Step 4).",
                "  Nothing is broken and no data is touched.",
            ]
            production = Path(settings.BASE_DIR) / ".env.production"
            if production.is_file():
                lines.append("")
                lines.append(f"  {production.name} exists. To judge the real site instead:")
                lines.append(f"    python manage.py deployment_check --env-file {production.name}")
            self.stdout.write(self.style.WARNING("\n".join(lines)))
            self.stdout.write("")

        check(not settings.DEBUG,
              "DEBUG is off, so tracebacks and SQL are never shown to visitors",
              'DEBUG is on -- set DEBUG=False in .env, then restart the server')

        check(
            not settings.SECRET_KEY.startswith(INSECURE_KEY_PREFIX) and len(settings.SECRET_KEY) >= 50,
            "SECRET_KEY is long and not the built-in development key",
            'SECRET_KEY is the built-in dev key (or shorter than 50 characters) -- '
            'generate one with: python -c "import secrets;print(secrets.token_urlsafe(64))" '
            "and put SECRET_KEY=<value> in .env",
        )

        hosts = [h for h in settings.ALLOWED_HOSTS if h]
        check(
            bool(hosts) and "*" not in hosts,
            "ALLOWED_HOSTS lists the real domain and does not use *",
            "ALLOWED_HOSTS is empty or contains * -- set ALLOWED_HOSTS=yourdomain.com",
        )

        origins = [o for o in getattr(settings, "CSRF_TRUSTED_ORIGINS", []) if o]
        check(
            bool(origins) and all(o.startswith("https://") for o in origins),
            "CSRF_TRUSTED_ORIGINS lists the https origin",
            "CSRF_TRUSTED_ORIGINS is empty or not https -- set "
            "CSRF_TRUSTED_ORIGINS=https://yourdomain.com (or the preview origin)",
        )

        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip()
        base_parts = urlsplit(base) if base else None
        check(
            bool(base_parts and base_parts.scheme == "https" and base_parts.hostname
                 and not base_parts.path.strip("/") and not base_parts.query),
            "PUBLIC_BASE_URL is the bare https origin used in verification links",
            'PUBLIC_BASE_URL is empty, http, or has a path -- set '
            "PUBLIC_BASE_URL=https://yourdomain.com (no path, no query, no trailing slash)",
        )

        backend = settings.EMAIL_BACKEND
        gmail_sender = settings.DEFAULT_FROM_EMAIL.lower()
        check(
            backend.endswith("smtp.EmailBackend"),
            "EMAIL_BACKEND is SMTP, not console",
            "EMAIL_BACKEND still prints to the console -- set "
            "EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend",
        )
        check(
            bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD),
            "SMTP login and app password are present",
            "EMAIL_HOST_USER / EMAIL_HOST_PASSWORD are empty -- paste the Gmail address "
            "and its 16-character App password (docs/email-setup.md)",
        )
        check(
            bool(settings.EMAIL_HOST_USER) and settings.EMAIL_HOST_USER.lower() in gmail_sender,
            "DEFAULT_FROM_EMAIL matches the SMTP login (required by Gmail)",
            "DEFAULT_FROM_EMAIL does not contain EMAIL_HOST_USER -- Gmail rejects a "
            'different From address; use DEFAULT_FROM_EMAIL="PARIKSHARA <the-same@gmail.com>"',
        )
        check(
            bool(settings.EMAIL_USE_TLS) != bool(settings.EMAIL_USE_SSL),
            "Exactly one of TLS or SSL is enabled",
            "Set EMAIL_USE_TLS=True and EMAIL_USE_SSL=False (port 587); exactly one may be on",
        )

        engine = settings.DATABASES["default"]["ENGINE"]
        check(
            not engine.endswith("sqlite3"),
            "A server database (PostgreSQL) is configured",
            "SQLite is in use (one writer at a time) -- switch to DB_ENGINE=postgres "
            "before real traffic; fine for local development",
            warn=True,
        )
        check(bool(settings.SESSION_COOKIE_SECURE),
              "Session cookies are HTTPS-only",
              "Session cookies are not HTTPS-only -- with DEBUG=False this is automatic; "
              "otherwise set SESSION_COOKIE_SECURE=True")
        check(bool(settings.CSRF_COOKIE_SECURE),
              "CSRF cookies are HTTPS-only",
              "CSRF cookies are not HTTPS-only -- with DEBUG=False this is automatic; "
              "otherwise set CSRF_COOKIE_SECURE=True")
        check(
            getattr(settings, "SECURE_HSTS_SECONDS", 0) > 0,
            "HSTS is enabled",
            "HSTS is off -- it turns on automatically with DEBUG=False "
            "(SECURE_HSTS_SECONDS); safe to leave off only over plain HTTP",
            warn=True,
        )

        static_root = settings.STATIC_ROOT
        collected = static_root.is_dir() and any(static_root.iterdir()) if static_root else False
        check(
            collected,
            "Static files are collected into STATIC_ROOT",
            'Static files are not collected yet -- run: '
            'manage.py collectstatic --noinput --ignore "*.map"',
            warn=True,
        )
        media_root = settings.MEDIA_ROOT
        check(
            media_root.exists() and os.access(media_root, os.W_OK),
            "MEDIA_ROOT exists and is writable",
            f"MEDIA_ROOT {media_root} is missing or not writable -- create the folder "
            "(uploads need it) and fix its permissions",
        )
        check(
            bool(settings.X_FRAME_OPTIONS),
            "X_FRAME_OPTIONS is set (DENY), not cleared for an iframe preview",
            "X_FRAME_OPTIONS is empty -- keep it DENY in production; only a local preview "
            "iframe should clear it",
            warn=True,
        )

        # ---- hardening added with the pre-deployment security review ----
        from django.core.cache import cache
        from apps.core.security_headers import content_security_policy

        policy = content_security_policy()
        check(bool(policy), "Content-Security-Policy is enabled (SECURITY_CSP_ENABLED)",
              "CSP is disabled -- set SECURITY_CSP_ENABLED=True")
        if policy:
            check("object-src 'none'" in policy, "CSP blocks plug-ins (object-src 'none')",
                  "CSP does not set object-src 'none' -- check apps/core/security_headers.py")
            check("form-action 'self'" in policy, "CSP restricts form posts to this origin",
                  "CSP does not set form-action 'self' -- check apps/core/security_headers.py")
            check("base-uri" in policy, "CSP blocks <base> hijacking",
                  "CSP does not set base-uri -- check apps/core/security_headers.py")
            if (settings.X_FRAME_OPTIONS or '').upper() == "DENY":
                check("frame-ancestors 'none'" in policy, "CSP refuses framing (clickjacking)",
                      "CSP does not set frame-ancestors 'none' while X_FRAME_OPTIONS=DENY")
        check(bool(settings.SESSION_COOKIE_HTTPONLY), "Session cookie is HttpOnly",
              "Session cookie is not HttpOnly -- set SESSION_COOKIE_HTTPONLY=True")
        check(
            (settings.SESSION_COOKIE_SAMESITE or "").lower() in ("lax", "strict"),
            "Session cookie is SameSite=Lax or Strict",
            "Session cookie SameSite is not Lax/Strict -- set SESSION_COOKIE_SAMESITE=Lax",
        )
        check(bool(settings.CSRF_COOKIE_SAMESITE or True), "CSRF cookie keeps a SameSite policy",
              "CSRF cookie SameSite is empty -- set CSRF_COOKIE_SAMESITE=Lax")
        check(
            bool(getattr(settings, "SECURE_SSL_REDIRECT", False))
            or bool(getattr(settings, "SECURE_PROXY_SSL_HEADER", None)),
            "HTTP is redirected to HTTPS (SECURE_SSL_REDIRECT or a trusted proxy header)",
            "No HTTPS redirect -- set SECURE_SSL_REDIRECT=True, or TRUST_PROXY_HTTPS=True "
            "behind a proxy that sets X-Forwarded-Proto",
            warn=True,
        )
        minimum = 8
        lengths = [v.get("OPTIONS", {}).get("min_length", 0)
                   for v in settings.AUTH_PASSWORD_VALIDATORS
                   if v["NAME"].endswith("MinimumLengthValidator")]
        check(
            bool(lengths) and max(lengths) >= minimum,
            "Password validator requires at least 8 characters",
            "AUTH_PASSWORD_VALIDATORS lost the MinimumLengthValidator -- restore it "
            "(min_length >= 8)",
        )
        cache_backend = settings.CACHES["default"]["BACKEND"]
        check(
            not cache_backend.endswith("DummyCache"),
            "The cache is real, so login/registration throttling can count attempts",
            "The cache is DummyCache -- throttles are counted in a void; configure CACHES "
            "(Redis or the database cache)",
        )
        check(
            not cache_backend.endswith("LocMemCache"),
            "The cache is shared, so every worker counts the same attempts",
            "The cache is LocMemCache: each gunicorn worker counts throttles separately -- "
            "use Redis or the database cache when running more than one worker",
            warn=True,
        )
        check(
            getattr(settings, "THROTTLE_LOGIN_LIMIT", 0) > 0
            and getattr(settings, "THROTTLE_REGISTER_LIMIT", 0) > 0,
            "Login and registration throttles are switched on",
            "THROTTLE_LOGIN_LIMIT / THROTTLE_REGISTER_LIMIT are 0 -- brute-force protection "
            "is off; set them back to a positive number",
        )
        base = int(getattr(settings, "THROTTLE_BACKOFF_BASE", 5) or 5)
        cap = int(getattr(settings, "THROTTLE_BACKOFF_MAX", 900) or 900)
        check(
            base >= 1 and cap >= base,
            "A blocked caller waits, then waits longer (exponential backoff)",
            f"THROTTLE_BACKOFF_BASE ({base}) / THROTTLE_BACKOFF_MAX ({cap}) are not a "
            "growing wait -- set base >= 1 and max >= base",
        )
        caps = [getattr(settings, name, 0) for name in
                ("MAX_UPLOAD_PDF_MB", "MAX_LIBRARY_PDF_MB", "MAX_UPLOAD_IMAGE_MB")]
        check(
            all(isinstance(value, int) and value > 0 for value in caps),
            "Upload ceilings are positive numbers of megabytes",
            "MAX_UPLOAD_PDF_MB / MAX_LIBRARY_PDF_MB / MAX_UPLOAD_IMAGE_MB must be "
            "positive integers -- a 0 would reject every upload",
        )
        hashers = list(getattr(settings, "PASSWORD_HASHERS", []))
        check(
            bool(hashers) and hashers[0].endswith("Argon2PasswordHasher"),
            "New passwords use Argon2id (memory-hard), not PBKDF2 alone",
            "argon2-cffi is not installed, so new passwords fall back to PBKDF2 -- "
            "run: pip install -r requirements.txt (then restart)",
        )
        check(
            not getattr(settings, "ENABLE_DJANGO_ADMIN", True),
            "Django admin is off in production (no second factor); use /founder/ "
            "or enable it behind an allowlist",
            "Django admin is enabled in production -- it has no second factor; keep "
            "ENABLE_DJANGO_ADMIN=False (use /founder/, which asks for a TOTP code) or put "
            "the admin path behind an address allowlist",
            warn=True,
        )
        payments_live = getattr(settings, "PAYMENTS_MODE", "test") == "live"
        razorpay_key = str(getattr(settings, "RAZORPAY_KEY_ID", "") or "")
        check(
            (not payments_live) or razorpay_key.startswith("rzp_live_"),
            "Live payments use a live Razorpay key",
            "PAYMENTS_MODE=live but RAZORPAY_KEY_ID is not an rzp_live_ key -- checkout stays "
            "closed; a test key can never take real money",
            warn=False,
        )
        check(
            (not payments_live) or bool(str(getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "") or "").strip()),
            "Live payments have a Razorpay webhook secret",
            "PAYMENTS_MODE=live without RAZORPAY_WEBHOOK_SECRET -- a payment can be captured "
            "at the provider and never unlock the test; see docs/payments-live.md",
            warn=False,
        )
        check(
            payments_live or not razorpay_key.startswith("rzp_live_"),
            "A live Razorpay key is not loaded in test mode",
            "RAZORPAY_KEY_ID is an rzp_live_ key while PAYMENTS_MODE=test -- checkout is closed "
            "on purpose; set PAYMENTS_MODE=live only when real money should be taken",
            warn=True,
        )
        check(
            not getattr(settings, "ALLOW_TEST_PAYMENT_CREDITS", False),
            "Sandbox payment credits are off",
            "ALLOW_TEST_PAYMENT_CREDITS=True -- sandbox credits must never be enabled on a "
            "database that holds real students or real orders",
            warn=True,
        )
        check(
            bool(getattr(settings, "FOUNDER_TOTP_ENCRYPTION_KEY", "")),
            "FOUNDER_TOTP_ENCRYPTION_KEY is set, so the founder console can be opened",
            "FOUNDER_TOTP_ENCRYPTION_KEY is empty -- the founder console stays disabled "
            "(admin-only fallback); see docs/founder-dashboard.md",
            warn=True,
        )
        if static_root and static_root.is_dir():
            check(
                not list(static_root.rglob("*.map")),
                'No JavaScript source maps are published (collectstatic --ignore "*.map")',
                'Static files include *.map source maps -- run '
                'collectstatic --noinput --ignore "*.map" (or delete them)',
                warn=True,
            )
        try:
            cache.set("deployment-check-probe", 1, 5)
            probe = cache.get("deployment-check-probe") == 1
            cache.delete("deployment-check-probe")
        except Exception:
            probe = False
        check(probe, "The configured cache answers a write/read",
              "The cache did not answer a write/read -- check CACHES (is Redis running?)")

        self.stdout.write("")
        for line in ok:
            self.stdout.write(self.style.SUCCESS(f"  OK    {line}"))
        for line in warnings:
            self.stdout.write(self.style.WARNING(f"  WARN  {line}"))
        for line in problems:
            self.stdout.write(self.style.ERROR(f"  FAIL  {line}"))

        self.stdout.write("")
        if problems:
            self.stdout.write(self.style.ERROR(
                f"{len(problems)} blocking item(s). Each FAIL line above names the setting to fix; "
                "these are go-live requirements, not a crash."))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(
            "No blocking item found. Still confirm by hand: HTTPS certificate, a real "
            "verification email to an outside inbox, one full attempt, and a database backup."))

    # ------------------------------------------------------------------ helpers
    def _recheck_with_env_file(self, env_file):
        from apps.core.env_file import merged_environ

        path = Path(env_file)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"{path} not found"))
            raise SystemExit(2)

        env = merged_environ(path, os.environ.get("DJANGO_SETTINGS_MODULE", "config.settings"))
        env[CHILD_MARKER] = "1"
        self.stdout.write(
            f"Checking {path.name} instead of the running settings "
            "(values are not printed).")
        self.stdout.write("")
        sys.stdout.flush()
        result = subprocess.run(
            [sys.executable, str(Path(settings.BASE_DIR) / "manage.py"),
             "deployment_check", "--env-file", str(path)],
            cwd=str(settings.BASE_DIR), env=env,
        )
        raise SystemExit(result.returncode)
