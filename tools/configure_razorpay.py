"""Write the Razorpay settings into .env, with the secrets typed invisibly.

    .\\venv\\Scripts\\python.exe tools\\configure_razorpay.py

Get the values from Razorpay -> Account & Settings -> API Keys, and the webhook
secret from Account & Settings -> Webhooks. This build accepts TEST keys only;
live keys are refused on purpose until the live checklist is complete.
"""
from __future__ import annotations

import argparse
import getpass
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV = ROOT / ".env"

MANAGED = (
    "RAZORPAY_KEY_ID",
    "RAZORPAY_KEY_SECRET",
    "RAZORPAY_WEBHOOK_SECRET",
    "ALLOW_TEST_PAYMENT_CREDITS",
)


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def quote_value(value: str) -> str:
    if value == "":
        return ""
    if any(ch in value for ch in " #\"'"):
        return '"' + value.replace('"', '\\"') + '"'
    return value


def apply_settings(text: str, values: dict[str, str]) -> str:
    remaining = dict(values)
    lines: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        key = (stripped.split("=", 1)[0].strip()
               if "=" in stripped and not stripped.startswith("#") else None)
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


def prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{label}{suffix}: ").strip()
    return answer or default


def secret(label: str) -> str:
    return getpass.getpass(f"{label} (typing is hidden): ").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(DEFAULT_ENV))
    parser.add_argument("--key-id")
    parser.add_argument("--key-secret-stdin", action="store_true",
                        help="read the key secret from the first stdin line (automation)")
    parser.add_argument("--no-test-credits", action="store_true",
                        help="leave ALLOW_TEST_PAYMENT_CREDITS as it is")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    env_path = Path(args.env)
    current = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    existing = read_env(env_path)

    key_id = args.key_id or prompt("Razorpay Key ID (starts with rzp_test_)", existing.get("RAZORPAY_KEY_ID", ""))
    if not re.fullmatch(r"rzp_(test|live)_[A-Za-z0-9]+", key_id):
        print("That does not look like a Razorpay key id (rzp_test_... or rzp_live_...).")
        return 1
    if key_id.startswith("rzp_live_"):
        print()
        print("This build refuses LIVE keys on purpose: checkout is test-mode only.")
        print("Use the test keys now; the live checklist lives in docs/razorpay-setup.md.")
        return 1

    if args.key_secret_stdin:
        key_secret = sys.stdin.readline().strip()
    else:
        key_secret = secret("Razorpay Key Secret")
    if not key_secret:
        print("No key secret entered. Nothing was written.")
        return 1
    webhook_secret = secret("Webhook secret (blank to keep the current one)") or existing.get(
        "RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        print("Warning: without a webhook secret, Razorpay callbacks are rejected (503).")

    values = {
        "RAZORPAY_KEY_ID": key_id,
        "RAZORPAY_KEY_SECRET": key_secret,
        "RAZORPAY_WEBHOOK_SECRET": webhook_secret,
    }
    debug = str(existing.get("DEBUG", "True")).lower() in ("true", "1", "yes")
    enable_credits = (not args.no_test_credits) and debug and key_id.startswith("rzp_test_")
    if enable_credits:
        values["ALLOW_TEST_PAYMENT_CREDITS"] = "True"

    if args.dry_run:
        for key, value in values.items():
            print(f"{key}={'***' if 'SECRET' in key else value}")
        return 0

    if env_path.exists():
        backup = env_path.with_name(env_path.name + ".bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(env_path, backup)
        print(f"Backup written to {backup.name}")

    env_path.write_text(apply_settings(current, values), encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass

    print(f"Updated {env_path}")
    if enable_credits:
        print("Test credits enabled for this DEBUG sandbox so checkout can complete.")
    else:
        print("Test credits left unchanged; with DEBUG off the checkout gate stays closed.")
    print("Restart the server, then run:  python manage.py razorpay_status")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
