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

    def add_arguments(self, parser):
        parser.add_argument(
            "--probe", action="store_true",
            help="also check that the mail ports are reachable from this machine "
                 "(a TCP connect only: no login, no message)",
        )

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
        if options.get("probe"):
            self._probe(host, out)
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


    def _probe(self, host, out):
        """Can this machine even open a connection to the mail server?

        A bare TCP connect (no login, no message) separates "the network blocks
        SMTP" from "the password or From address is wrong" -- the two failures
        look identical in a Django error.
        """
        import socket
        import ssl

        if not host:
            out("")
            out("Reachability: skipped (EMAIL_HOST is empty).")
            return
        out("")
        out(f"Reachability to {host} (no login, no mail):")
        reachable = {}
        targets = [(settings.EMAIL_PORT, "configured port", None)]
        if settings.EMAIL_PORT != 587:
            targets.append((587, "STARTTLS", "starttls"))
        if settings.EMAIL_PORT != 465:
            targets.append((465, "SSL", "ssl"))
        for port, label, mode in targets:
            try:
                with socket.create_connection((host, port), timeout=8) as raw:
                    if mode == "ssl":
                        context = ssl.create_default_context()
                        with context.wrap_socket(raw, server_hostname=host):
                            pass
                    elif mode == "starttls":
                        raw.settimeout(8)
                        if raw.recv(200):
                            raw.sendall(b"EHLO localhost\r\n")
                            raw.recv(400)
                reachable[port] = True
                out(f"  port {port:<4} reachable ({label})")
            except Exception as exc:  # noqa: BLE001 - the point is to report it
                reachable[port] = False
                out(f"  port {port:<4} blocked or refused ({type(exc).__name__}) ({label})")
        for line in probe_advice(reachable, settings.EMAIL_PORT):
            out("  " + line)


def probe_advice(reachable, configured_port):
    """One concrete next step from the port results, instead of a list."""
    configured_ok = reachable.get(configured_port)
    if configured_ok:
        return [
            f"Port {configured_port} answers, so the network is fine: a failure now is",
            "the Gmail login itself. Create a new App password and paste all 16",
            "characters into EMAIL_HOST_PASSWORD, then run check_smtp_delivery again.",
        ]
    if reachable.get(465):
        return [
            f"Port {configured_port} is blocked but 465 answers. Put these three lines",
            "in .env, restart the server, then run the delivery check again:",
            "    EMAIL_PORT=465",
            "    EMAIL_USE_SSL=True",
            "    EMAIL_USE_TLS=False",
        ]
    if reachable.get(587):
        return [
            f"Port {configured_port} is blocked but 587 answers. Put these three lines",
            "in .env, restart the server, then run the delivery check again:",
            "    EMAIL_PORT=587",
            "    EMAIL_USE_SSL=False",
            "    EMAIL_USE_TLS=True",
        ]
    return [
        "Both 587 and 465 are blocked from this machine: an antivirus, a campus or an",
        "ISP filter is stopping SMTP before any password is read. Allow this Python",
        "executable in the antivirus, try a mobile hotspot, or use the console backend",
        "while developing (EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend).",
        "A normal VPS is usually unaffected.",
    ]
