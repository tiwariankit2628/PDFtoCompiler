#!/usr/bin/env python
"""Run the go-live report against a production env file, leaving .env alone.

On your own machine the app reads ``.env``, which is the development profile
(``DEBUG=True``), so ``manage.py deployment_check`` always fails there. This
tool loads a second file -- normally ``.env.production`` -- into the child
process only, then runs the same command in it. ``.env`` is never touched.

    # once: create the file with a random SECRET_KEY and DEBUG=False
    .\\venv\\Scripts\\python.exe tools\\check_production_env.py --init
    # fill the domain + Gmail lines by answering three questions
    .\\venv\\Scripts\\python.exe tools\\check_production_env.py --fill
    # then, any time:
    .\\venv\\Scripts\\python.exe tools\\check_production_env.py
    # prove the Gmail App password works (nothing is sent without --send-test):
    .\\venv\\Scripts\\python.exe tools\\check_production_env.py --smtp-test

Exit code is the deployment check's own: 0 = no blocking item.
"""
import argparse
import getpass
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = ".env.production"
LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")

# Lines the template cannot guess, written by --fill.
PLACEHOLDER_DOMAIN = "yourdomain.com"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


def parse_env(path):
    """KEY=VALUE lines only; quotes and trailing comments are tolerated."""
    values = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        match = LINE.match(raw)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value[:1] in ('"', "'") and value[-1:] == value[:1] and len(value) > 1:
            value = value[1:-1]
        else:
            # .env.example documents values inline ("7200     # MinerU is slow").
            # python-dotenv stops at " #" for unquoted values, so do the same.
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key] = value
    return values


def write_values(path, updates):
    """Replace existing keys in place and append the ones that are missing."""
    kept = []
    seen = set()
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        match = LINE.match(raw)
        if match and not raw.lstrip().startswith("#") and match.group(1) in updates:
            key = match.group(1)
            kept.append(f"{key}={updates[key]}")
            seen.add(key)
            continue
        kept.append(raw)
    missing = [(key, value) for key, value in updates.items() if key not in seen]
    if missing:
        kept.extend(["", "# Filled by tools/check_production_env.py --fill"])
        kept.extend(f"{key}={value}" for key, value in missing)
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def create_env_file(target):
    example = BASE_DIR / ".env.example"
    if not example.is_file():
        raise SystemExit(f"missing template: {example}")
    lines = []
    for raw in example.read_text(encoding="utf-8-sig").splitlines():
        match = LINE.match(raw)
        if match and not raw.lstrip().startswith("#"):
            key = match.group(1)
            if key == "DEBUG":
                lines.append("DEBUG=False")
                continue
            if key == "SECRET_KEY":
                lines.append(f"SECRET_KEY={secrets.token_urlsafe(64)}")
                continue
        lines.append(raw)
    header = [
        "# Production environment for this install. Never commit this file.",
        "# Values are read at process start: restart the service after editing.",
        "# Check it with: python tools/check_production_env.py",
        "",
    ]
    target.write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    print(f"created {target}")
    return target


def clean_domain(raw):
    """Accept 'https://a.example/', 'a.example', 'http://a.example:8000'."""
    value = (raw or "").strip()
    if not value:
        return ""
    if "//" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    host = parts.hostname or ""
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    return host


def fill_values(values, *, domain=None, email=None, app_password=None):
    """Ask for the handful of values that only the operator can know."""
    interactive = domain is None or email is None or app_password is None
    if domain is None:
        if sys.stdin.isatty():
            print("Which domain will students open? (host only, no https://)")
            print("  No domain yet? That is fine -- put any host here to rehearse the")
            print("  check and re-run --fill later; nothing breaks. A free HTTPS name")
            print("  works today: yourname.duckdns.org (docs/server-setup.md).")
            domain = input("  domain: ")
        else:
            raise SystemExit("--domain is required when stdin is not a terminal")
    host = clean_domain(domain)
    if not host:
        raise SystemExit("empty domain -- nothing written")

    if email is None:
        current = values.get("EMAIL_HOST_USER") or "pariksharasupport@gmail.com"
        if sys.stdin.isatty():
            email = input(f"  gmail address [{current}]: ").strip() or current
        else:
            email = current
    if "@" not in email:
        raise SystemExit(f"that does not look like an email address: {email!r}")

    if app_password is None:
        if sys.stdin.isatty():
            print("  Gmail App password (16 characters, not your normal password).")
            print("  Google Account > Security > 2-Step Verification > App passwords.")
            app_password = getpass.getpass("  app password: ")
        else:
            app_password = values.get("EMAIL_HOST_PASSWORD", "")

    updates = {
        "DEBUG": "False",
        "ALLOWED_HOSTS": host,
        "CSRF_TRUSTED_ORIGINS": f"https://{host}",
        "PUBLIC_BASE_URL": f"https://{host}",
        "TRUST_PROXY_HTTPS": "True",
        "EMAIL_BACKEND": SMTP_BACKEND,
        "EMAIL_HOST_USER": email,
        "EMAIL_HOST_PASSWORD": app_password,
        "DEFAULT_FROM_EMAIL": f'"PARIKSHARA <{email}>"',
    }
    for key, value in updates.items():
        values[key] = value.strip('"')
    return updates, bool(app_password)


def placeholder_keys(values):
    """Values still holding a template/example string rather than a real one."""
    stale = []
    for key in ("ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "PUBLIC_BASE_URL"):
        if PLACEHOLDER_DOMAIN in (values.get(key) or ""):
            stale.append(key)
    return stale


def django_env(env_path, settings_module):
    """The child process environment: the env file wins over the local .env.

    settings.py calls load_dotenv(".env") without override=True, so the values
    below win and an empty value stays empty instead of silently falling back to
    the development default.
    """
    values = parse_env(env_path)
    if not values:
        raise SystemExit(f"{env_path} has no KEY=VALUE lines")
    env = dict(os.environ)
    env.update(values)
    env["DJANGO_SETTINGS_MODULE"] = settings_module
    return env, values


def run_manage(arguments, env):
    sys.stdout.flush()
    return subprocess.run(
        [sys.executable, str(BASE_DIR / "manage.py"), *arguments],
        cwd=str(BASE_DIR), env=env,
    ).returncode


def run_check(env_path, settings_module="config.settings"):
    env, values = django_env(env_path, settings_module)

    stale = placeholder_keys(values)
    if stale:
        print(f"Note: {', '.join(stale)} still contain the example domain "
              f"'{PLACEHOLDER_DOMAIN}'. Fine for a dry run; replace it before going live.")
        print("")

    print(f"Checking {env_path.name} ({len(values)} settings) -- values are not printed.")
    print("")
    code = run_manage(["deployment_check"], env)
    print("")
    if code == 0:
        print(f"Verdict from {env_path.name}: no blocking item. Safe to point the domain here.")
        print("SMTP note: a green line only means a value is present. Prove delivery with")
        print("  python manage.py check_smtp_delivery you@gmail.com --confirm-send")
    else:
        print(f"Verdict from {env_path.name}: fix the FAIL lines above, then run this again.")
    return code


def run_smtp(env_path, settings_module, recipient=None):
    """Prove the App password works, without touching the local .env."""
    env, _ = django_env(env_path, settings_module)
    print(f"Mail settings from {env_path.name}:")
    print("")
    code = run_manage(["email_status"], env)
    if recipient:
        print("")
        print(f"Sending one real message to {recipient} ...")
        code = run_manage(["check_smtp_delivery", recipient, "--confirm-send"], env) or code
        print("")
        if code == 0:
            print("Gmail accepted the login and the message left the server.")
        else:
            print("Gmail rejected the login. An App password cannot be recovered --")
            print("create a new one at https://myaccount.google.com/apppasswords")
            print("(2-Step Verification must be on), then run --fill again.")
    else:
        print("")
        print("To prove delivery too, pass an inbox you control:")
        print(f"  {sys.executable} tools/check_production_env.py --send-test you@gmail.com")
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "env_file", nargs="?", default=DEFAULT_ENV_FILE,
        help=f"file to read (default: {DEFAULT_ENV_FILE})",
    )
    parser.add_argument(
        "--init", action="store_true",
        help="create the file from .env.example with a random SECRET_KEY",
    )
    parser.add_argument(
        "--fill", action="store_true",
        help="write DEBUG/domain/CSRF/PUBLIC_BASE_URL/SMTP lines into the file",
    )
    parser.add_argument("--domain", help="public host, e.g. parikshara.example or 1.2.3.4")
    parser.add_argument("--email", help="Gmail address used to send verification mail")
    parser.add_argument(
        "--app-password", dest="app_password",
        help="Gmail App password (prefer the prompt: this form lands in shell history)",
    )
    parser.add_argument(
        "--smtp-test", dest="smtp_test", action="store_true",
        help="show the mail settings this env file produces (sends nothing)",
    )
    parser.add_argument(
        "--send-test", dest="send_test", metavar="RECIPIENT",
        help="also send one real message, proving Gmail accepts the App password",
    )
    parser.add_argument("--settings", default="config.settings")
    args = parser.parse_args(argv)

    env_path = Path(args.env_file)
    if not env_path.is_absolute():
        env_path = BASE_DIR / env_path

    if args.init:
        if env_path.exists():
            raise SystemExit(f"{env_path.name} already exists; edit it, or use --fill")
        create_env_file(env_path)
        print("")
        print("Next: python tools/check_production_env.py --fill")
        return 0

    if args.fill:
        if not env_path.is_file():
            create_env_file(env_path)
        updates, has_password = fill_values(
            parse_env(env_path),
            domain=args.domain, email=args.email, app_password=args.app_password,
        )
        write_values(env_path, updates)
        print("")
        print(f"written to {env_path.name}: {', '.join(updates)}")
        if not has_password:
            print("EMAIL_HOST_PASSWORD is still empty -- paste the 16-character Gmail")
            print("App password (docs/email-setup.md) and run the check again.")
        print("")
        return run_check(env_path, args.settings)

    if not env_path.is_file():
        raise SystemExit(
            f"{env_path} not found. Create it with:\n"
            f"  {sys.executable} tools/check_production_env.py --init\n"
            f"  {sys.executable} tools/check_production_env.py --fill"
        )

    if args.smtp_test or args.send_test:
        return run_smtp(env_path, args.settings, args.send_test)

    return run_check(env_path, args.settings)


if __name__ == "__main__":
    sys.exit(main())
