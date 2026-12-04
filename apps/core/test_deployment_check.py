"""The go-live report must block obviously unsafe settings and allow a real one."""
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

STRONG_KEY = "x" * 64


class DeploymentCheckTests(SimpleTestCase):
    @override_settings(
        DEBUG=False,
        SECRET_KEY=STRONG_KEY,
        ALLOWED_HOSTS=["parikshara.example"],
        CSRF_TRUSTED_ORIGINS=["https://parikshara.example"],
        PUBLIC_BASE_URL="https://parikshara.example",
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST_USER="support@parikshara.example",
        EMAIL_HOST_PASSWORD="app-password",
        DEFAULT_FROM_EMAIL="PARIKSHARA <support@parikshara.example>",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
        X_FRAME_OPTIONS="DENY",
    )
    def test_a_production_shaped_configuration_passes(self):
        out = StringIO()
        call_command("deployment_check", stdout=out)
        self.assertIn("No blocking item found", out.getvalue())
        self.assertNotIn("app-password", out.getvalue())

    @override_settings(
        DEBUG=True,
        SECRET_KEY="django-insecure-cbt-default-dev-key-change-in-production-random-hash-98213",
        PUBLIC_BASE_URL="http://127.0.0.1:8000",
        EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
        EMAIL_HOST_USER="",
        EMAIL_HOST_PASSWORD="",
    )
    def test_development_defaults_are_reported_as_blocking(self):
        out = StringIO()
        with self.assertRaises(SystemExit):
            call_command("deployment_check", stdout=out)
        body = out.getvalue()
        # A FAIL line must say what is wrong and what to change -- the old report
        # printed the healthy wording on the failing line, which read backwards.
        self.assertIn("Development profile detected", body)
        self.assertIn("DEBUG is on -- set DEBUG=False", body)
        self.assertIn("SECRET_KEY", body)
        self.assertIn("PUBLIC_BASE_URL", body)
        self.assertNotIn("FAIL  DEBUG is off", body)

    @override_settings(
        DEBUG=False,
        SECRET_KEY=STRONG_KEY,
        ALLOWED_HOSTS=["parikshara.example"],
        CSRF_TRUSTED_ORIGINS=["https://parikshara.example"],
        PUBLIC_BASE_URL="https://parikshara.example",
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST_USER="support@parikshara.example",
        EMAIL_HOST_PASSWORD="app-password",
        DEFAULT_FROM_EMAIL="PARIKSHARA <support@parikshara.example>",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
    )
    def test_the_production_profile_does_not_warn_about_the_dev_profile(self):
        out = StringIO()
        call_command("deployment_check", stdout=out)
        body = out.getvalue()
        self.assertNotIn("Development profile detected", body)
        self.assertNotIn("FAIL", body)
