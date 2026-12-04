"""The one-command helper must keep .env intact while adding the founder key."""
import importlib.util
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TOOL = Path(settings.BASE_DIR) / "tools" / "setup_founder.py"
spec = importlib.util.spec_from_file_location("setup_founder", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class SetupFounderToolTests(SimpleTestCase):
    def test_read_env_ignores_comments_and_quotes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text('# comment\nDEBUG=False\nNAME="a b"\n', encoding="utf-8")
            values = tool.read_env(path)
            self.assertEqual(values["DEBUG"], "False")
            self.assertEqual(values["NAME"], "a b")

    def test_write_key_appends_once_and_keeps_other_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("DEBUG=False\nSECRET_KEY=abc\n", encoding="utf-8")
            tool.write_key(path, "KEY1")
            tool.write_key(path, "KEY2")
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("FOUNDER_TOTP_ENCRYPTION_KEY="), 1)
            self.assertIn("FOUNDER_TOTP_ENCRYPTION_KEY=KEY2", text)
            self.assertIn("SECRET_KEY=abc", text)

    def test_base64_padding_survives_reading_the_env_file(self):
        """Fernet keys end with '='; splitting on every '=' would truncate them."""
        import tempfile
        from cryptography.fernet import Fernet
        key = Fernet.generate_key().decode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(f"FOUNDER_TOTP_ENCRYPTION_KEY={key}\n", encoding="utf-8")
            self.assertEqual(tool.read_env(path)["FOUNDER_TOTP_ENCRYPTION_KEY"], key)
            self.assertTrue(tool.valid_key(tool.read_env(path)["FOUNDER_TOTP_ENCRYPTION_KEY"]))

    def test_confirm_accepts_only_yes(self):
        from unittest.mock import patch
        for answer, expected in (("y", True), ("YES", True), ("n", False), ("", False)):
            with patch("builtins.input", return_value=answer):
                self.assertEqual(tool.confirm("?"), expected, answer)
        with patch("builtins.input", side_effect=EOFError):
            self.assertFalse(tool.confirm("?"))

    def test_a_generated_fernet_key_is_valid(self):
        from cryptography.fernet import Fernet
        self.assertTrue(tool.valid_key(Fernet.generate_key().decode()))
        self.assertFalse(tool.valid_key("not-a-key"))
        self.assertFalse(tool.valid_key(""))
