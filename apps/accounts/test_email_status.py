"""The operator-facing mail report must be honest and print no secrets."""
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings


class EmailStatusCommandTests(SimpleTestCase):
    def run_command(self):
        out = StringIO()
        call_command("email_status", stdout=out)
        return out.getvalue()

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
        PUBLIC_BASE_URL="",
    )
    def test_reports_a_missing_public_base_url(self):
        output = self.run_command()
        self.assertIn("PUBLIC_BASE_URL is empty", output)
        self.assertIn("console backend prints", output)
        self.assertIn("check_smtp_delivery", output)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        PUBLIC_BASE_URL="https://parikshara.example",
        EMAIL_HOST="smtp.gmail.com",
        EMAIL_HOST_USER="someone@gmail.com",
        EMAIL_HOST_PASSWORD="secret-app-password",
        DEFAULT_FROM_EMAIL="other@gmail.com",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        DEBUG=False,
    )
    def test_flags_a_gmail_sender_mismatch_without_leaking_the_password(self):
        output = self.run_command()
        self.assertIn("Gmail rejects a From address", output)
        self.assertNotIn("secret-app-password", output)
        self.assertNotIn("someone@gmail.com", output)  # login is never echoed

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        PUBLIC_BASE_URL="https://parikshara.example",
        EMAIL_HOST="smtp.gmail.com",
        EMAIL_HOST_USER="someone@gmail.com",
        EMAIL_HOST_PASSWORD="secret-app-password",
        DEFAULT_FROM_EMAIL="PARIKSHARA <someone@gmail.com>",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        DEBUG=False,
    )
    def test_reports_a_healthy_configuration(self):
        output = self.run_command()
        self.assertIn("No configuration problem found", output)
