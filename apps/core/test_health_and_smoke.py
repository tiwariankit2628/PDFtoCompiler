"""The probe and the smoke test are the first things used after every release."""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse


class HealthCheckTests(TestCase):
    def test_healthz_reports_ok_without_authentication(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})

    def test_healthz_never_leaks_settings_or_versions(self):
        body = self.client.get(reverse("healthz")).content.decode()
        self.assertNotIn("Django", body)
        self.assertNotIn("sqlite", body.lower())

    def test_a_database_failure_answers_503_instead_of_500(self):
        with patch("django.db.connection.cursor", side_effect=RuntimeError("db down")):
            response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["database"], "unavailable")


@override_settings(PUBLIC_BASE_URL="", FOUNDER_TOTP_ENCRYPTION_KEY="")
class SmokeTestCommandTests(TestCase):
    def run_command(self):
        out, err = StringIO(), StringIO()
        try:
            call_command("smoke_test", stdout=out, stderr=err)
        except SystemExit as exit_error:
            return out.getvalue(), exit_error.code
        return out.getvalue(), 0

    def test_a_misconfigured_release_fails_with_a_non_zero_exit(self):
        body, code = self.run_command()
        self.assertIn("PUBLIC_BASE_URL is a bare https origin", body)
        self.assertIn("founder TOTP key is present", body)
        self.assertEqual(code, 1)

    def test_the_pages_and_database_are_still_reported(self):
        body, _ = self.run_command()
        self.assertIn("connection works", body)
        self.assertIn("home answers 200", body)
        self.assertIn("healthz answers 200", body)
        self.assertIn("pricing answers 200", body)

    def test_the_command_never_prints_secrets(self):
        body, _ = self.run_command()
        self.assertNotIn("SECRET_KEY=", body)
        self.assertNotIn("EMAIL_HOST_PASSWORD=", body)
