#!/usr/bin/env python
"""Run the go-live report against a production env file, leaving .env alone.

On your own machine the app reads ``.env``, which is the development profile
(``DEBUG=True``), so ``manage.py deployment_check`` always fails there. This
tool loads a second file -- normally ``.env.production`` -- into the child
process only, then runs the same command in it. Nothing is written, nothing is
switched over, and no value is printed.

    .\\venv\\Scripts\\python.exe tools\\check_production_env.py --init
    # edit .env.production (it prints which lines)
    .\\venv\\Scripts\\python.exe tools\\check_production_env.py

Exit code is the deployment check's own: 0 = no blocking item.
"""
import argparse
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = ".env.production"
LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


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


def create_env_file(target):
    example = BASE_DIR / ".env.example"
    if not example.is_file():
        raise SystemExit(f"missing template: {example}")
    lines = []
    replaced = set()
    for raw in example.read_text(encoding="utf-8-sig").splitlines():
        match = LINE.match(raw)
        if match and match.group(1) in {"DEBUG", "SECRET_KEY"}:
            key = match.group(1)
            if key == "DEBUG":
                lines.append("DEBUG=False")
            else:
                lines.append(f"SECRET_KEY={secrets.token_urlsafe(64)}")
            replaced.add(key)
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
    print("")
    print("Now edit these lines (the rest already has safe defaults):")
    print("  ALLOWED_HOSTS=yourdomain.com")
    print("  CSRF_TRUSTED_ORIGINS=https://yourdomain.com")
    print("  PUBLIC_BASE_URL=https://yourdomain.com")
    print("  EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend")
    print("  EMAIL_HOST_USER=pariksharasupport@gmail.com")
    print("  EMAIL_HOST_PASSWORD=<16-character Google app password>")
    print("")
    print(f"Then run: python tools/check_production_env.py {target.name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "env_file", nargs="?", default=DEFAULT_ENV_FILE,
        help=f"file to read (default: {DEFAULT_ENV_FILE})",
    )
    parser.add_argument(
        "--init", action="store_true",
        help=f"create the file from .env.example with a random SECRET_KEY",
    )
    parser.add_argument("--settings", default="config.settings")
    args = parser.parse_args(argv)

    env_path = Path(args.env_file)
    if not env_path.is_absolute():
        env_path = BASE_DIR / env_path

    if args.init:
        if env_path.exists():
            raise SystemExit(f"{env_path.name} already exists; edit it or delete it first")
        create_env_file(env_path)
        return 0

    if not env_path.is_file():
        raise SystemExit(
            f"{env_path} not found. Create it with:\n"
            f"  {sys.executable} tools/check_production_env.py --init"
        )

    values = parse_env(env_path)
    if not values:
        raise SystemExit(f"{env_path} has no KEY=VALUE lines")

    env = dict(os.environ)
    env.update(values)
    env["DJANGO_SETTINGS_MODULE"] = args.settings
    # settings.py calls load_dotenv(".env") without override=True, so the values
    # above win and an empty value here stays empty instead of silently falling
    # back to the development default.

    print(f"Checking {env_path.name} ({len(values)} settings) -- values are not printed.")
    print("")
    result = subprocess.run(
        [sys.executable, str(BASE_DIR / "manage.py"), "deployment_check"],
        cwd=str(BASE_DIR), env=env,
    )
    print("")
    if result.returncode == 0:
        print(f"Verdict from {env_path.name}: no blocking item. Safe to point the domain here.")
    else:
        print(f"Verdict from {env_path.name}: fix the FAIL lines above, then run this again.")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
