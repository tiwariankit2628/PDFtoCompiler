"""tools/configure_email.py must pick a port that actually answers."""
import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

TOOL = Path(__file__).resolve().parents[2] / "tools" / "configure_email.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("configure_email", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ModeSelectionTests(SimpleTestCase):
    def choose(self, reachable):
        tool = load_tool()
        return tool.choose_mode("smtp.gmail.com", probe=lambda host, port: port in reachable)

    def test_an_open_587_keeps_starttls(self):
        self.assertEqual(self.choose({587}), "tls")

    def test_a_blocked_587_falls_back_to_465(self):
        # The usual Windows antivirus/ISP case behind SMTPServerDisconnected.
        self.assertEqual(self.choose({465}), "ssl")

    def test_nothing_reachable_writes_nothing(self):
        self.assertIsNone(self.choose(set()))

    def test_the_mode_table_matches_the_ports(self):
        tool = load_tool()
        self.assertEqual(tool.MODES["tls"][0], 587)
        self.assertEqual(tool.MODES["ssl"][0], 465)
        # Exactly one of TLS/SSL may be on, or Django refuses to send.
        for port, use_tls, use_ssl in tool.MODES.values():
            self.assertNotEqual(use_tls, use_ssl)


class ExistingPasswordTests(SimpleTestCase):
    def test_the_stored_password_is_found_and_unquoted(self):
        tool = load_tool()
        text = 'DEBUG=True\nEMAIL_HOST_PASSWORD="abcd efgh ijkl mnop"\n'
        self.assertEqual(tool.existing_password(text), "abcdefghijklmnop")

    def test_a_missing_or_commented_value_counts_as_absent(self):
        tool = load_tool()
        self.assertEqual(tool.existing_password("DEBUG=True\n"), "")
        self.assertEqual(tool.existing_password("# EMAIL_HOST_PASSWORD=x\n"), "")


class ExistingValueTests(SimpleTestCase):
    def test_the_public_url_is_reused_instead_of_asking(self):
        tool = load_tool()
        text = 'PUBLIC_BASE_URL="http://127.0.0.1:8000/"\n'
        self.assertEqual(tool.existing_value(text, "PUBLIC_BASE_URL").rstrip("/"),
                         "http://127.0.0.1:8000")
