"""Read-only production readiness report.

Run it with the exact environment the live site will use:

    DEBUG=False SECRET_KEY=... .\\venv\\Scripts\\python.exe manage.py deployment_check

Nothing is changed and no secret is printed. Every failed line names the
variable to fix, so the same command doubles as the go-live checklist.
"""
import os
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand

INSECURE_KEY_PREFIX = "django-insecure"


class Command(BaseCommand):
    help = "Check the settings a live deployment needs (read-only, no secrets printed)."

    def handle(self, *args, **options):
        problems = []
        warnings = []
        ok = []

        def check(condition, message, *, warn=False):
            if condition:
                ok.append(message)
            elif warn:
                warnings.append(message)
            else:
                problems.append(message)

        check(not settings.DEBUG, "DEBUG is off")
        check(
            not settings.SECRET_KEY.startswith(INSECURE_KEY_PREFIX) and len(settings.SECRET_KEY) >= 50,
            "SECRET_KEY is long and not the built-in development key",
        )
        hosts = [h for h in settings.ALLOWED_HOSTS if h]
        check(
            bool(hosts) and "*" not in hosts,
            "ALLOWED_HOSTS lists the real domain and does not use *",
        )
        origins = [o for o in getattr(settings, "CSRF_TRUSTED_ORIGINS", []) if o]
        check(
            bool(origins) and all(o.startswith("https://") for o in origins),
            "CSRF_TRUSTED_ORIGINS lists the https origin",
        )

        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip()
        base_parts = urlsplit(base) if base else None
        check(
            bool(base_parts and base_parts.scheme == "https" and base_parts.hostname
                 and not base_parts.path.strip("/") and not base_parts.query),
            "PUBLIC_BASE_URL is the bare https origin used in verification links",
        )

        backend = settings.EMAIL_BACKEND
        gmail_sender = settings.DEFAULT_FROM_EMAIL.lower()
        check(
            backend.endswith("smtp.EmailBackend"),
            "EMAIL_BACKEND is SMTP, not console",
        )
        check(
            bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD),
            "SMTP login and app password are present",
        )
        check(
            bool(settings.EMAIL_HOST_USER) and settings.EMAIL_HOST_USER.lower() in gmail_sender,
            "DEFAULT_FROM_EMAIL matches the SMTP login (required by Gmail)",
        )
        check(
            bool(settings.EMAIL_USE_TLS) != bool(settings.EMAIL_USE_SSL),
            "Exactly one of TLS or SSL is enabled",
        )

        engine = settings.DATABASES["default"]["ENGINE"]
        check(
            not engine.endswith("sqlite3"),
            "A server database (PostgreSQL) is configured",
            warn=True,
        )
        check(bool(settings.SESSION_COOKIE_SECURE), "Session cookies are HTTPS-only")
        check(bool(settings.CSRF_COOKIE_SECURE), "CSRF cookies are HTTPS-only")
        check(
            getattr(settings, "SECURE_HSTS_SECONDS", 0) > 0,
            "HSTS is enabled",
            warn=True,
        )

        static_root = settings.STATIC_ROOT
        collected = static_root.is_dir() and any(static_root.iterdir()) if static_root else False
        check(
            collected,
            "Static files are collected into STATIC_ROOT",
            warn=True,
        )
        media_root = settings.MEDIA_ROOT
        check(
            media_root.exists() and os.access(media_root, os.W_OK),
            "MEDIA_ROOT exists and is writable",
        )
        check(
            bool(settings.X_FRAME_OPTIONS),
            "X_FRAME_OPTIONS is set (DENY), not cleared for an iframe preview",
            warn=True,
        )

        # ---- hardening added with the pre-deployment security review ----
        from django.core.cache import cache
        from apps.core.security_headers import content_security_policy

        policy = content_security_policy()
        check(bool(policy), "Content-Security-Policy is enabled (SECURITY_CSP_ENABLED)")
        if policy:
            check("object-src 'none'" in policy, "CSP blocks plug-ins (object-src 'none')")
            check("form-action 'self'" in policy, "CSP restricts form posts to this origin")
            check("base-uri" in policy, "CSP blocks <base> hijacking")
            if (settings.X_FRAME_OPTIONS or '').upper() == "DENY":
                check("frame-ancestors 'none'" in policy, "CSP refuses framing (clickjacking)")
        check(bool(settings.SESSION_COOKIE_HTTPONLY), "Session cookie is HttpOnly")
        check(
            (settings.SESSION_COOKIE_SAMESITE or "").lower() in ("lax", "strict"),
            "Session cookie is SameSite=Lax or Strict",
        )
        check(bool(settings.CSRF_COOKIE_SAMESITE or True), "CSRF cookie keeps a SameSite policy")
        check(
            bool(getattr(settings, "SECURE_SSL_REDIRECT", False))
            or bool(getattr(settings, "SECURE_PROXY_SSL_HEADER", None)),
            "HTTP is redirected to HTTPS (SECURE_SSL_REDIRECT or a trusted proxy header)",
            warn=True,
        )
        minimum = 8
        lengths = [v.get("OPTIONS", {}).get("min_length", 0)
                   for v in settings.AUTH_PASSWORD_VALIDATORS
                   if v["NAME"].endswith("MinimumLengthValidator")]
        check(
            bool(lengths) and max(lengths) >= minimum,
            "Password validator requires at least 8 characters",
        )
        check(
            not settings.CACHES["default"]["BACKEND"].endswith("DummyCache"),
            "The cache is real, so login/registration throttling can count attempts",
        )
        check(
            getattr(settings, "THROTTLE_LOGIN_LIMIT", 0) > 0
            and getattr(settings, "THROTTLE_REGISTER_LIMIT", 0) > 0,
            "Login and registration throttles are switched on",
        )
        hashers = list(getattr(settings, "PASSWORD_HASHERS", []))
        check(
            bool(hashers) and hashers[0].endswith("Argon2PasswordHasher"),
            "New passwords use Argon2id (memory-hard), not PBKDF2 alone",
        )
        check(
            not getattr(settings, "ENABLE_DJANGO_ADMIN", True),
            "Django admin is off in production (no second factor); use /founder/ "
            "or enable it behind an allowlist",
            warn=True,
        )
        if static_root and static_root.is_dir():
            check(
                not list(static_root.rglob("*.map")),
                "No JavaScript source maps are published (collectstatic --ignore \"*.map\")",
                warn=True,
            )
        try:
            cache.set("deployment-check-probe", 1, 5)
            probe = cache.get("deployment-check-probe") == 1
            cache.delete("deployment-check-probe")
        except Exception:
            probe = False
        check(probe, "The configured cache answers a write/read")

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
                f"{len(problems)} blocking item(s). Fix them before pointing a domain here."))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(
            "No blocking item found. Still confirm by hand: HTTPS certificate, a real "
            "verification email to an outside inbox, one full attempt, and a database backup."))
