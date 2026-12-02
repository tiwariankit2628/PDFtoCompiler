"""The .env helper must rewrite managed keys without disturbing the rest."""
import importlib.util
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TOOL = Path(settings.BASE_DIR) / "tools" / "configure_email.py"
spec = importlib.util.spec_from_file_location("configure_email", TOOL)
configure_email = importlib.util.module_from_spec(spec)
spec.loader.exec_module(configure_email)


class ApplySettingsTests(SimpleTestCase):
    def test_replaces_keys_in_place_and_keeps_comments(self):
        original = (
            "# keep me\n"
            "SECRET_KEY=abc\n"
            "EMAIL_HOST=localhost\n"
            "EMAIL_USE_TLS=True\n"
        )
        updated = configure_email.apply_settings(
            original,
            {"EMAIL_HOST": "smtp.gmail.com", "EMAIL_USE_TLS": "False", "PUBLIC_BASE_URL": ""},
        )
        self.assertIn("# keep me", updated)
        self.assertIn("SECRET_KEY=abc", updated)
        self.assertIn("EMAIL_HOST=smtp.gmail.com", updated)
        self.assertIn("EMAIL_USE_TLS=False", updated)
        self.assertIn("PUBLIC_BASE_URL=", updated)
        self.assertNotIn("localhost", updated)
        self.assertEqual(updated.count("EMAIL_HOST="), 1)

    def test_quotes_values_with_spaces(self):
        updated = configure_email.apply_settings(
            "", {"DEFAULT_FROM_EMAIL": "PARIKSHARA <pariksharasupport@gmail.com>"})
        self.assertIn('DEFAULT_FROM_EMAIL="PARIKSHARA <pariksharasupport@gmail.com>"', updated)

    def test_appends_missing_keys(self):
        updated = configure_email.apply_settings("DEBUG=True\n", {"EMAIL_PORT": "587"})
        self.assertIn("DEBUG=True", updated)
        self.assertIn("EMAIL_PORT=587", updated)
        self.assertTrue(updated.endswith("\n"))

    def test_does_not_rewrite_commented_examples(self):
        original = "# EMAIL_HOST_USER=<dedicated Gmail address>\n"
        updated = configure_email.apply_settings(original, {"EMAIL_HOST_USER": "me@gmail.com"})
        self.assertIn("# EMAIL_HOST_USER=<dedicated Gmail address>", updated)
        self.assertIn("\nEMAIL_HOST_USER=me@gmail.com", updated)

    def test_managed_keys_cover_everything_the_smtp_recipe_needs(self):
        for key in (
            "EMAIL_BACKEND",
            "EMAIL_HOST",
            "EMAIL_PORT",
            "EMAIL_USE_TLS",
            "EMAIL_USE_SSL",
            "EMAIL_HOST_USER",
            "EMAIL_HOST_PASSWORD",
            "DEFAULT_FROM_EMAIL",
            "PUBLIC_BASE_URL",
        ):
            self.assertIn(key, configure_email.MANAGED_KEYS)
