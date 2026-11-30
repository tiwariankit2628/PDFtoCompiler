"""The env-file checker must read the same values python-dotenv reads.

A wrong parse here is silent and dangerous: it would report a green production
profile that the real process can never load.
"""
import importlib.util
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

TOOL = Path(__file__).resolve().parents[2] / "tools" / "check_production_env.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("check_production_env", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EnvFileParsingTests(SimpleTestCase):
    def parse(self, body):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env.production"
            path.write_text(body, encoding="utf-8")
            return load_tool().parse_env(path)

    def test_inline_comments_are_not_part_of_the_value(self):
        values = self.parse("MINERU_TIMEOUT_SECONDS=7200     # slow on CPU\n")
        self.assertEqual(values["MINERU_TIMEOUT_SECONDS"], "7200")

    def test_quotes_are_removed_and_spaces_inside_kept(self):
        values = self.parse('DEFAULT_FROM_EMAIL="PARIKSHARA <a@b.com>"\n')
        self.assertEqual(values["DEFAULT_FROM_EMAIL"], "PARIKSHARA <a@b.com>")

    def test_empty_values_stay_empty_instead_of_falling_back(self):
        # An empty key must override the development default, not disappear.
        values = self.parse("EMAIL_HOST_PASSWORD=\n")
        self.assertEqual(values["EMAIL_HOST_PASSWORD"], "")

    def test_comment_lines_and_blank_lines_are_skipped(self):
        values = self.parse("# DEBUG=True\n\nDEBUG=False\n")
        self.assertEqual(values, {"DEBUG": "False"})
