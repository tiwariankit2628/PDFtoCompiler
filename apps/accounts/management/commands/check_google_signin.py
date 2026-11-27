"""Read-only, local configuration check for the optional Google sign-in flow."""
import os
import re
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from apps.accounts.google_signin import configuration_status


ISSUE_MESSAGES = {
    "disabled": "Set GOOGLE_SIGN_IN_ENABLED=True in the site's private environment.",
    "client_id": "Set GOOGLE_OAUTH_CLIENT_ID to the Google OAuth Web application client ID.",
    "client_secret": "Set GOOGLE_OAUTH_CLIENT_SECRET to that client's secret privately.",
    "origin": (
        "Set PUBLIC_BASE_URL to the exact site origin without a path or query. "
        "Use HTTPS, or loopback HTTP only for local development with DEBUG=True."
    ),
}


def _safe_callback_to_display(callback):
    """Do not reflect a credential or terminal control characters from settings."""
    if not callback.isascii() or any(not "!" <= char <= "~" for char in callback):
        return False
    credentials = (settings.GOOGLE_OAUTH_CLIENT_ID, settings.GOOGLE_OAUTH_CLIENT_SECRET)
    decoded = unquote(callback).casefold()
    return not any(isinstance(value, str) and value and value.casefold() in decoded for value in credentials)


class Command(BaseCommand):
    help = "Check Google Sign-In settings locally without contacting Google or changing data."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--env-file", default=str(Path(settings.BASE_DIR) / ".env"),
                            help="Compare the loaded settings with this file (defaults to .env)")

    def handle(self, *args, **options):
        origin, issues = configuration_status()
        if issues:
            self.stdout.write("Google Sign-In is not ready. Check these settings:")
            for issue in issues:
                self.stdout.write(f"- {ISSUE_MESSAGES[issue]}")
        else:
            self.stdout.write("The Google button is enabled by the current local settings.")

        if origin:
            callback = origin + reverse("accounts:google_callback")
            if _safe_callback_to_display(callback):
                self.stdout.write(f"Current callback URL to register in Google Cloud: {callback}")
            else:
                self.stdout.write("Callback URL hidden: check PUBLIC_BASE_URL for misplaced credentials or unusual characters.")
        else:
            self.stdout.write("Set a valid PUBLIC_BASE_URL to determine the callback URL.")

        self._report_overrides(options["env_file"])

        project_number = self._project_number()
        if project_number:
            self.stdout.write(
                f"This client ID belongs to Google Cloud project number {project_number}.")
            self.stdout.write(
                "Find that project at https://console.cloud.google.com/cloud-resource-manager "
                "(the number column), then open its Clients page; a client never lives outside "
                "the project it was created in.")

        self.stdout.write(
            "Local format check only: Google credentials, consent, network access and database migrations "
            "were not verified. Restart the site after changes and test with a Google account you control."
        )
        self.stdout.write("Existing process environment variables take precedence over values in .env.")
        if issues:
            raise CommandError("Google Sign-In is not configured; correct the settings listed above.")

    @staticmethod
    def _project_number():
        """Google prefixes every OAuth client ID with the owning project number."""
        client_id = settings.GOOGLE_OAUTH_CLIENT_ID
        if not isinstance(client_id, str):
            return ""
        match = re.fullmatch(r"(\d{6,20})-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client_id)
        return match.group(1) if match else ""

    @staticmethod
    def _file_values(path):
        values = {}
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
        return values

    def _report_overrides(self, path):
        """Explain the classic trap: the shell wins over .env, silently."""
        values = self._file_values(path)
        if values is None:
            self.stdout.write(f"No settings file at {path}; only the process environment is used.")
            return
        watched = ("GOOGLE_SIGN_IN_ENABLED", "GOOGLE_OAUTH_CLIENT_ID",
                   "GOOGLE_OAUTH_CLIENT_SECRET", "PUBLIC_BASE_URL")
        overridden = [key for key in watched
                      if key in values and (os.environ.get(key) or "") != values[key]]
        if overridden:
            self.stdout.write(self.style.WARNING(
                "The running process uses different values than " f"{path} for: {', '.join(overridden)}."))
            self.stdout.write(
                "A shell/Windows environment variable is overriding the file " "(python-dotenv never overrides one). "
                "Clear it, or restart the site from a shell where it is unset.")
        else:
            self.stdout.write(f"Settings file in use: {path}")
