"""Command-line helper that writes the email settings into .env.

Usage (Windows PowerShell, from the project root):

    .\\venv\\Scripts\\python.exe tools\\configure_email.py
    .\\venv\\Scripts\\python.exe tools\\configure_email.py --base-url http://127.0.0.1:8000
    .\\venv\\Scripts\\python.exe tools\\configure_email.py --mode auto --keep-password

--mode auto probes 587 and 465 and writes the one that answers, which is the
usual fix for "SMTPServerDisconnected" on Windows (antivirus, campus or ISP
blocking 587).

The app password is read without echoing it, is never printed back, and the
previous .env is kept as a timestamped backup. Nothing here is a secret store:
for a public deployment keep the same values in the host's environment instead.
"""
from __future__ import annotations

import argparse
import getpass
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV = ROOT / ".env"

MANAGED_KEYS = (
    "EMAIL_BACKEND",
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_USE_TLS",
    "EMAIL_USE_SSL",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
    "DEFAULT_FROM_EMAIL",
    "PUBLIC_BASE_URL",
)


def quote_value(value: str) -> str:
    """Quote only when the value would otherwise break python-dotenv."""
    if value == "":
        return ""
    if any(ch in value for ch in " #\"'"):
        return '"' + value.replace('"', '\\"') + '"'
    return value


def apply_settings(text: str, values: dict[str, str]) -> str:
    """Return .env text with the managed keys replaced, order and comments kept."""
    remaining = dict(values)
    lines: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        key = stripped.split("=", 1)[0].strip() if "=" in stripped and not stripped.startswith("#") else None
        if key in remaining:
            lines.append(f"{key}={quote_value(remaining.pop(key))}")
        else:
            lines.append(raw)
    if remaining:
        if lines and lines[-1].strip():
            lines.append("")
        for key, value in remaining.items():
            lines.append(f"{key}={quote_value(value)}")
    return "\n".join(lines) + "\n"


def existing_value(text: str, wanted: str) -> str:
    """The value already in the env file, or "" when the key is absent."""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == wanted:
            return value.strip().strip('"').strip("'")
    return ""


def existing_password(text: str) -> str:
    """The App password already in the env file, spaces removed, or ""."""
    return existing_value(text, "EMAIL_HOST_PASSWORD").replace(" ", "")


def prompt(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{label}{suffix}: ").strip()
    return answer or (default or "")


def prompt_secret(label: str) -> str:
    if not sys.stdin.isatty():
        return getpass.getpass(label + ": ")
    return getpass.getpass(label + " (typing is hidden): ")


MODES = {
    # name: (port, use_tls, use_ssl)
    "tls": (587, "True", "False"),
    "ssl": (465, "False", "True"),
}


def probe_port(host: str, port: int, timeout: float = 8.0) -> bool:
    """Bare TCP connect: no login, no message. True when the port answers."""
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def choose_mode(host: str, probe=probe_port):
    """Pick the TLS mode that this network actually allows.

    Some antivirus products and campus/ISP filters drop port 587 before the SMTP
    conversation starts, which Django reports as SMTPServerDisconnected. Port 465
    often still works, so try the configured port first, then the other one.
    """
    if probe(host, 587):
        return "tls"
    if probe(host, 465):
        return "ssl"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(DEFAULT_ENV), help="path to the .env file")
    parser.add_argument("--gmail", help="Gmail address that sends verification mail")
    parser.add_argument("--base-url", help="public origin used inside the verification link")
    parser.add_argument("--dry-run", action="store_true", help="show the keys that would change, write nothing")
    parser.add_argument("--keep-password", action="store_true",
                        help="reuse the app password already stored in .env")
    parser.add_argument("--password-stdin", action="store_true",
                        help="read the app password from the first line of stdin (automation)")
    parser.add_argument("--mode", choices=["tls", "ssl", "auto"],
                        help="587 STARTTLS, 465 SSL, or 'auto' to probe which one works here")
    args = parser.parse_args()

    env_path = Path(args.env)
    current = env_path.read_text(encoding="utf-8") if env_path.exists() else ""

    gmail = args.gmail or prompt("Gmail address that will send mail", "pariksharasupport@gmail.com")
    if "@" not in gmail:
        print("That does not look like an email address.")
        return 1
    password = ""
    if args.keep_password:
        stored = existing_password(current)
        if not stored:
            # --keep-password with nothing to keep would silently write a config
            # that cannot log in; ask for the value instead.
            print("There is no App password in the env file yet, so there is nothing to keep.")
            print("Create one at https://myaccount.google.com/apppasswords (16 characters).")
            try:
                if args.password_stdin:
                    password = sys.stdin.readline().strip().replace(" ", "")
                else:
                    password = prompt_secret("Google app password").replace(" ", "")
            except EOFError:
                # No terminal (a script or CI call): say so instead of a traceback.
                print("No terminal to ask for the password. Pass --password-stdin.")
                return 1
            if not password:
                print("No app password entered. Nothing was written.")
                return 1
    if not args.keep_password:
        if args.password_stdin:
            password = sys.stdin.readline().strip().replace(" ", "")
        else:
            print("Google Account -> Security -> 2-Step Verification -> App passwords.")
            print("A normal Gmail password will NOT work; you need the 16-character app password.")
            password = prompt_secret("Google app password").replace(" ", "")
        if not password:
            print("No app password entered. Nothing was written.")
            print("Create one at https://myaccount.google.com/apppasswords and run this again,")
            print("or pass --keep-password to reuse the value already in .env.")
            return 1
        if len(password) != 16:
            print(f"Warning: an app password is 16 characters, this one is {len(password)}. Saving anyway.")

    stored_base = existing_value(current, "PUBLIC_BASE_URL").rstrip("/")
    try:
        base_url = (args.base_url
                    or (prompt("Public address students open (no trailing slash)",
                               stored_base or "http://127.0.0.1:8000")))
    except EOFError:
        base_url = stored_base or "http://127.0.0.1:8000"
    base_url = base_url.rstrip("/")

    mode = args.mode or "tls"
    if mode == "auto":
        print("Checking which mail port this network allows (587 then 465) ...")
        detected = choose_mode("smtp.gmail.com")
        if not detected:
            print("")
            print("Neither 587 nor 465 answers from this machine, so the block is local:")
            print("an antivirus/web filter, a campus or an ISP rule. Nothing was written.")
            print("Options: allow this Python executable in the antivirus, try a mobile")
            print("hotspot, or keep EMAIL_BACKEND=console while developing. A normal VPS")
            print("is usually unaffected.")
            return 1
        mode = detected
        print(f"Port {'465 (SSL)' if mode == 'ssl' else '587 (STARTTLS)'} answers; using it.")
    port, use_tls, use_ssl = MODES[mode]

    values = {
        "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "EMAIL_HOST": "smtp.gmail.com",
        "EMAIL_PORT": str(port),
        "EMAIL_USE_TLS": use_tls,
        "EMAIL_USE_SSL": use_ssl,
        "EMAIL_HOST_USER": gmail,
        "DEFAULT_FROM_EMAIL": f"PARIKSHARA <{gmail}>",
        "PUBLIC_BASE_URL": base_url,
    }
    if password:
        values["EMAIL_HOST_PASSWORD"] = password

    if args.dry_run:
        for key, value in values.items():
            shown = "(unchanged)" if key == "EMAIL_HOST_PASSWORD" else value
            print(f"{key}={shown}")
        return 0

    if env_path.exists():
        backup = env_path.with_name(env_path.name + ".bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(env_path, backup)
        print(f"Backup written to {backup.name}")

    updated = apply_settings(current, values)
    env_path.write_text(updated, encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    print(f"Updated {env_path}")
    print("Restart the server, then run:  python manage.py email_status")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
