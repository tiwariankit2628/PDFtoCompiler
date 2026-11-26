"""One command that connects the founder account to an authenticator app.

    .\\venv\\Scripts\\python.exe tools\\setup_founder.py

It does three things, in order:

1. makes sure FOUNDER_TOTP_ENCRYPTION_KEY exists in .env (and restarts itself
   so Django picks it up),
2. enrolls the chosen account and prints a QR code plus the setup key,
3. offers to check one live code so a mistake is caught immediately.

No secret is written to logs; the QR image it saves is meant to be deleted after
the phone has scanned it.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV = ROOT / ".env"
QR_FILE = ROOT / "founder-2fa.png"
ENV_KEY = "FOUNDER_TOTP_ENCRYPTION_KEY"


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def write_key(path: Path, key: str) -> None:
    from cryptography.fernet import Fernet  # local import: only needed here

    if path.exists():
        backup = path.with_name(path.name + ".bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(path, backup)
        print(f"Backup written to {backup.name}")
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = []
    replaced = False
    for line in text.splitlines():
        if line.strip().startswith(ENV_KEY + "="):
            lines.append(f"{ENV_KEY}={key}")
            replaced = True
        else:
            lines.append(line)
    if not replaced:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{ENV_KEY}={key}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def valid_key(value: str) -> bool:
    try:
        from cryptography.fernet import Fernet
        Fernet(value.encode())
        return True
    except Exception:
        return False


def ensure_key(env_path: Path) -> None:
    """Create the key if it is missing or malformed, then restart this script."""
    from cryptography.fernet import Fernet

    current = read_env(env_path).get(ENV_KEY, "")
    if current and valid_key(current):
        os.environ[ENV_KEY] = current
        return
    key = Fernet.generate_key().decode()
    write_key(env_path, key)
    reason = "was missing" if not current else "was not a valid Fernet key"
    print(f"FOUNDER_TOTP_ENCRYPTION_KEY {reason}; a new one was written to {env_path.name}.")
    print("Keep that file private - losing this key means re-enrolling every authenticator.\n")
    # Reload the process so Django reads the new value.
    os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])


def check_code(username: str) -> bool:
    """Read one live code and compare it with the seed stored for this account."""
    if not sys.stdin or not sys.stdin.isatty():
        print("  Skipped the code check (no interactive terminal).")
        return False
    print()
    print("  Open the app entry for this account and type the 6 digits it shows.")
    try:
        code = input("  6-digit code (blank to skip): ").strip().replace(" ", "")
    except EOFError:
        return False
    if not code:
        print("  No code entered; enrollment is active but unconfirmed.")
        return False

    import pyotp
    from apps.core.founder_security import decrypt_secret
    from apps.core.models import FounderAccess

    access = FounderAccess.objects.filter(user__username=username, is_enabled=True).first()
    if not access:
        print("  Could not read the stored seed; try opening /founder/ directly.")
        return False
    secret = decrypt_secret(access)
    totp = pyotp.TOTP(secret, digits=6, interval=30)
    if totp.verify(code, valid_window=1):
        print("  Code accepted. The authenticator is set up correctly.")
        return True
    print("  That code does not match.")
    print("  Check that the app shows 6 digits, a 30-second period, and that the phone")
    print("  clock is set to automatic. Delete the entry and scan the QR again if needed.")
    return False


def confirm(question: str) -> bool:
    """Ask for a yes/no answer; anything but y/yes means no."""
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def eligible_usernames() -> list[str]:
    from apps.accounts.models import User
    from apps.core.founder_security import founder_role_eligible

    people = User.objects.filter(is_active=True).order_by("username")
    return [person.username for person in people if founder_role_eligible(person)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", help="the SUPER_ADMIN account to enroll")
    parser.add_argument("--env", default=str(DEFAULT_ENV), help="path to .env")
    parser.add_argument("--no-verify", action="store_true", help="skip the live code check")
    parser.add_argument("--no-qr-file", action="store_true", help="do not save a QR image")
    parser.add_argument("--replace", action="store_true",
                        help="replace an authenticator that is already linked (new phone, lost app)")
    args = parser.parse_args()

    env_path = Path(args.env)
    ensure_key(env_path)

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()

    from django.core.management import CommandError, call_command

    candidates = eligible_usernames()
    if not candidates:
        print("No account is eligible yet.")
        print("Founder access needs an active SUPER_ADMIN account with a usable password")
        print("and a verified email address. Create or fix that account first, then run this again.")
        return 1

    from apps.core.models import FounderAccess

    linked = set(
        FounderAccess.objects.filter(is_enabled=True).values_list("user__username", flat=True)
    )

    username = (args.username or "").strip()
    if not username:
        if len(candidates) == 1:
            username = candidates[0]
            print(f"Only one eligible account found, enrolling '{username}'.")
        else:
            print("Accounts that can be enrolled:")
            for name in candidates:
                state = "already linked to an authenticator" if name in linked else "no authenticator yet"
                print(f"  - {name}  ({state})")
            print("\nType the username you actually sign in with - usually the one marked")
            print("'no authenticator yet'.")
            for attempt in range(3):
                username = input("Exact username to enroll: ").strip()
                if username in candidates:
                    break
                print(f"  '{username}' is not in the list. Try again.")
            else:
                print(f"Nothing was enrolled. Eligible accounts: {', '.join(candidates)}")
                return 1
    if username not in candidates:
        print(f"'{username}' is not an eligible account. Choose one of: {', '.join(candidates)}")
        return 1

    # Already enrolled? Explain the one safe way to move to a new phone.
    from apps.accounts.models import User

    if FounderAccess.objects.filter(user=User.objects.get(username=username), is_enabled=True).exists():
        print(f"'{username}' already has an authenticator linked. Its secret is not shown again.")
        replace = args.replace or confirm(
            "Replace it with a new authenticator now? The old app entry stops working. [y/N] ")
        if not replace:
            print("Nothing was changed. To replace it later, run this again with --replace.")
            return 2
        try:
            call_command("founder_access", "revoke", username=username, confirm=True)
            print(f"Old authenticator unlinked for '{username}'. Creating a new one...\n")
        except CommandError as error:
            print(f"Could not unlink the old authenticator: {error}")
            return 1

    kwargs = {"username": username, "confirm": True, "no_tips": True}
    if not args.no_qr_file:
        kwargs["qr"] = str(QR_FILE)

    try:
        call_command("founder_access", "grant", **kwargs)
    except CommandError as error:
        print(f"\nNothing was enrolled: {error}")
        return 1

    confirmed = False
    if not args.no_verify:
        confirmed = check_code(username)

    print("\nNext:")
    if confirmed:
        print("  1. Sign in at /auth/login/ , then open /founder/ and enter the account")
        print("     password plus a fresh code from the app you just linked.")
        if not args.no_qr_file:
            print(f"  2. Delete {QR_FILE.name} - it contains your setup secret.")
    else:
        print("  1. Scan the QR code above (or the saved image) with Google Authenticator,")
        print("     Authy or Microsoft Authenticator and keep the new 6-digit entry.")
        print("  2. Sign in at /auth/login/ , then open /founder/ and enter the account")
        print("     password plus a fresh code from that app.")
        if not args.no_qr_file:
            print(f"  3. Delete {QR_FILE.name} - it contains your setup secret.")
        print("\n  Not confirmed yet: run with --verify after scanning, or just try /founder/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
