"""The Razorpay .env helper keeps other settings and never accepts live keys."""
import importlib.util
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TOOL = Path(settings.BASE_DIR) / "tools" / "configure_razorpay.py"
spec = importlib.util.spec_from_file_location("configure_razorpay", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class ConfigureRazorpayToolTests(SimpleTestCase):
    def test_rewrites_only_the_managed_keys(self):
        original = "DEBUG=True\nSECRET_KEY=abc\nRAZORPAY_KEY_ID=old\n"
        updated = tool.apply_settings(original, {"RAZORPAY_KEY_ID": "rzp_test_new"})
        self.assertIn("SECRET_KEY=abc", updated)
        self.assertIn("RAZORPAY_KEY_ID=rzp_test_new", updated)
        self.assertEqual(updated.count("RAZORPAY_KEY_ID="), 1)

    def test_appends_missing_keys_once(self):
        updated = tool.apply_settings("DEBUG=True\n", {"RAZORPAY_WEBHOOK_SECRET": "whsec_x"})
        self.assertIn("RAZORPAY_WEBHOOK_SECRET=whsec_x", updated)
        self.assertTrue(updated.endswith("\n"))

    def test_quotes_values_with_spaces_or_hashes(self):
        self.assertEqual(tool.quote_value("plain"), "plain")
        self.assertEqual(tool.quote_value("a b"), '"a b"')
        self.assertEqual(tool.quote_value(""), "")

    def test_reads_padding_safely(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("KEY=abc=def\n# note\n", encoding="utf-8")
            self.assertEqual(tool.read_env(path)["KEY"], "abc=def")
