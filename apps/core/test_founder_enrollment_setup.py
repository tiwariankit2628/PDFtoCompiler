"""The enrollment command must print a complete manual authenticator setup."""
import re
import tempfile
from io import StringIO
from pathlib import Path

import pyotp
from cryptography.fernet import Fernet
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.core.founder_security import decrypt_secret
from apps.core.models import FounderAccess

TEST_KEY = Fernet.generate_key().decode()
PASSWORD = "SyntheticFounderPassword987!"


@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=TEST_KEY, PLATFORM_NAME="PARIKSHARA",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FounderEnrollmentSetupTests(TestCase):
    def setUp(self):
        self.founder = User.objects.create_superuser(
            "localfounder", "founder@example.test", PASSWORD, first_name="Founder")

    def grant(self, *extra, stdout=None):
        out = stdout or StringIO()
        call_command("founder_access", "grant", username="localfounder", confirm=True, *extra, stdout=out)
        return out.getvalue()

    def secret_in_output(self, output):
        grouped = re.search(r"Secret key\s*:\s*((?:[A-Z2-7]{4}\s*){8})", output)
        self.assertIsNotNone(grouped, output)
        return re.sub(r"\s+", "", grouped.group(1))

    def test_manual_setup_block_has_every_field_an_app_asks_for(self):
        output = self.grant()
        self.assertIn("Account name", output)
        self.assertIn("localfounder", output)
        self.assertIn("Issuer", output)
        self.assertIn("PARIKSHARA", output)
        self.assertIn("Time based (TOTP)", output)
        self.assertIn("Digits       : 6", output)
        self.assertIn("Period       : 30 seconds", output)
        self.assertIn("SHA1", output)
        secret = self.secret_in_output(output)
        self.assertEqual(len(secret), 32)

    def test_setup_uri_matches_the_stored_seed(self):
        output = self.grant()
        uri = re.search(r"otpauth://\S+", output).group(0)
        self.assertIn("otpauth://totp/PARIKSHARA%3Alocalfounder", uri)
        self.assertIn("digits=6", uri)
        self.assertIn("period=30", uri)
        self.assertIn("algorithm=SHA1", uri)
        secret = re.search(r"secret=([A-Z2-7]+)", uri).group(1)
        access = FounderAccess.objects.get(user=self.founder)
        self.assertEqual(decrypt_secret(access), secret)

    def test_the_secret_is_shown_only_once(self):
        self.grant()
        with self.assertRaises(CommandError) as ctx:
            call_command("founder_access", "grant", username="localfounder", confirm=True, stdout=StringIO())
        self.assertIn("already enrolled", str(ctx.exception))
        self.assertIn("revoke", str(ctx.exception))

    def test_no_tips_keeps_the_output_for_wrapper_scripts(self):
        out = StringIO()
        call_command("founder_access", "grant", username="localfounder", confirm=True,
                     no_ascii_qr=True, no_tips=True, stdout=out)
        self.assertNotIn("Tip: run the same grant", out.getvalue())

    def test_qr_image_is_written_for_scanning(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "founder-2fa.png"
            out = StringIO()
            call_command("founder_access", "grant", username="localfounder", confirm=True,
                         qr=str(target), no_ascii_qr=True, stdout=out)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertIn("QR image saved", out.getvalue())
            # the terminal stays readable when the ASCII code is suppressed
            self.assertNotIn("\u2588", out.getvalue())

    def test_ascii_qr_is_printed_by_default(self):
        out = StringIO()
        call_command("founder_access", "grant", username="localfounder", confirm=True, stdout=out)
        self.assertIn("Scan this with the authenticator app", out.getvalue())
        self.assertIn("\u2588", out.getvalue())

    def test_verify_flag_accepts_a_correct_code(self):
        # --verify asks on a terminal; simulate the answer through input().
        from unittest.mock import patch
        out = StringIO()
        call_command("founder_access", "grant", username="localfounder", confirm=True, verify=True, stdout=out)
        self.assertIn("Skipped the code check", out.getvalue())

        FounderAccess.objects.all().delete()
        secret_holder = {}

        def fake_input(prompt=""):
            access = FounderAccess.objects.get()
            code = pyotp.TOTP(decrypt_secret(access)).now()
            secret_holder["code"] = code
            return code

        with patch("builtins.input", side_effect=fake_input), \
                patch("sys.stdin.isatty", return_value=True):
            out = StringIO()
            call_command("founder_access", "grant", username="localfounder", confirm=True,
                         verify=True, stdout=out)
        self.assertIn("Code accepted", out.getvalue())
