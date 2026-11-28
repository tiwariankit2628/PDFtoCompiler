"""Read-only report of the mail settings that verification depends on.

Nothing is sent and no secret is printed. The goal is a single, honest
answer to "why did the verification email never arrive?".
"""
from email.utils import parseaddr
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Show how verification email is configured (no mail is sent)."

    def handle(self, *args, **options):
        out = self.stdout.write
        backend = settings.EMAIL_BACKEND
        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
        host = settings.EMAIL_HOST or ""
        sender = parseaddr(settings.DEFAULT_FROM_EMAIL)[1]

        out("Mail configuration")
        out(f"  backend          : {backend}")
        out(f"  from address     : {sender or '(empty)'}")
        out(f"  smtp host / port : {host or '(empty)'}:{settings.EMAIL_PORT}")
        out(f"  TLS / SSL        : {settings.EMAIL_USE_TLS} / {settings.EMAIL_USE_SSL}")
        out(f"  login configured : {'yes' if settings.EMAIL_HOST_USER else 'no'}"
            f" (password {'set' if settings.EMAIL_HOST_PASSWORD else 'missing'})")
        out(f"  PUBLIC_BASE_URL  : {base or '(empty)'}")
        out(f"  resend cooldown  : {settings.EMAIL_VERIFICATION_RESEND_SECONDS}s")
        budget = int(getattr(settings, "EMAIL_DAILY_LIMIT", 0) or 0)
        out(f"  daily budget     : {budget if budget > 0 else 'no local limit'}")
        out(f"  link lifetime    : {settings.EMAIL_VERIFICATION_MAX_AGE // 3600}h")
        out(f"  code lifetime    : {settings.EMAIL_VERIFICATION_CODE_MAX_AGE // 60} min"
            f" ({settings.EMAIL_VERIFICATION_CODE_ATTEMPTS} attempts)")
        out("")

        problems = []
        if not base:
            problems.append(
                "PUBLIC_BASE_URL is empty, so no verification link can be built and "
                "every request reports \"unavailable\". Set it to the address students "
                "actually open, e.g. PUBLIC_BASE_URL=https://parikshara.com "
                "(http://127.0.0.1:8000 for local testing)."
            )
        else:
            parts = urlsplit(base)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                problems.append("PUBLIC_BASE_URL must be a plain http(s) origin, with no path or query.")
            elif not settings.DEBUG and parts.scheme != "https":
                problems.append("PUBLIC_BASE_URL must use https when DEBUG is off.")

        if backend.endswith("console.EmailBackend"):
            problems.append(
                "The console backend prints each message (including the six-digit "
                "code and the link) in the runserver window instead of delivering "
                "it. Fine for local testing; switch to SMTP before real students "
                "sign up."
            )
        elif backend.endswith("smtp.EmailBackend"):
            if settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD:
                if host.lower() == "smtp.gmail.com" and sender.casefold() != settings.EMAIL_HOST_USER.casefold():
                    problems.append(
                        "Gmail rejects a From address that differs from the login "
                        "account. Set DEFAULT_FROM_EMAIL to the same Gmail address."
                    )
            else:
                problems.append("SMTP is selected but the login or app password is missing.")
            if bool(settings.EMAIL_USE_TLS) == bool(settings.EMAIL_USE_SSL):
                problems.append("Enable exactly one of EMAIL_USE_TLS or EMAIL_USE_SSL.")
        elif backend.endswith("dummy.EmailBackend"):
            problems.append("The dummy backend discards every message.")

        if problems:
            out("Needs attention")
            for item in problems:
                out(f"  - {item}")
            out("")
            out("Then run: python manage.py check_smtp_delivery you@gmail.com --confirm-send")
        else:
            out("No configuration problem found.")
            out("Delivery is still not guaranteed: run "
                "python manage.py check_smtp_delivery you@gmail.com --confirm-send")
