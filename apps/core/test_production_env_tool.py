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


class FillTests(SimpleTestCase):
    """--fill must write real values over the template, without duplicating keys."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / ".env.production"
        self.path.write_text(
            "DEBUG=True\n"
            "SECRET_KEY=django-insecure-dev\n"
            "ALLOWED_HOSTS=localhost\n"
            'DEFAULT_FROM_EMAIL="PARIKSHARA <x@gmail.com>"\n',
            encoding="utf-8",
        )
        self.tool = load_tool()

    def tearDown(self):
        self._tmp.cleanup()

    def test_fill_writes_smtp_and_the_https_origin(self):
        updates, has_password = self.tool.fill_values(
            self.tool.parse_env(self.path),
            domain="https://parikshara.example/",
            email="support@parikshara.example",
            app_password="abcd-efgh-ijkl-mnop",
        )
        self.tool.write_values(self.path, updates)
        values = self.tool.parse_env(self.path)
        self.assertTrue(has_password)
        self.assertEqual(values["DEBUG"], "False")
        self.assertEqual(values["ALLOWED_HOSTS"], "parikshara.example")
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], "https://parikshara.example")
        self.assertEqual(values["PUBLIC_BASE_URL"], "https://parikshara.example")
        self.assertEqual(values["EMAIL_BACKEND"], self.tool.SMTP_BACKEND)
        self.assertEqual(values["DEFAULT_FROM_EMAIL"], "PARIKSHARA <support@parikshara.example>")

    def test_an_existing_key_is_replaced_not_appended_twice(self):
        updates, _ = self.tool.fill_values(
            self.tool.parse_env(self.path), domain="a.example",
            email="a@b.example", app_password="x",
        )
        self.tool.write_values(self.path, updates)
        body = self.path.read_text(encoding="utf-8")
        self.assertEqual(body.count("ALLOWED_HOSTS="), 1)
        self.assertEqual(body.count("DEFAULT_FROM_EMAIL="), 1)

    def test_a_port_is_kept_and_a_path_is_dropped(self):
        self.assertEqual(self.tool.clean_domain("http://a.example:8000/x"), "a.example:8000")
        self.assertEqual(self.tool.clean_domain("a.example"), "a.example")

    def test_the_template_domain_is_reported_as_stale(self):
        values = {"ALLOWED_HOSTS": "yourdomain.com"}
        self.assertEqual(self.tool.placeholder_keys(values), ["ALLOWED_HOSTS"])
        self.assertEqual(self.tool.placeholder_keys({"ALLOWED_HOSTS": "a.example"}), [])


class EnvFileModuleTests(SimpleTestCase):
    """The shared parser is used by the command too, so pin its behaviour here."""

    def test_merged_environ_lays_the_file_on_top(self):
        import tempfile
        from pathlib import Path as _Path

        from apps.core.env_file import merged_environ

        with tempfile.TemporaryDirectory() as folder:
            path = _Path(folder) / ".env.production"
            path.write_text("DEBUG=False\nEMAIL_HOST_PASSWORD=\n", encoding="utf-8")
            env = merged_environ(path, settings_module="config.settings")
        self.assertEqual(env["DEBUG"], "False")
        self.assertEqual(env["EMAIL_HOST_PASSWORD"], "")
        self.assertEqual(env["DJANGO_SETTINGS_MODULE"], "config.settings")


class EnvFileOptionTests(SimpleTestCase):
    def test_a_missing_env_file_exits_with_code_two(self):
        from django.core.management import call_command

        with self.assertRaises(SystemExit) as caught:
            call_command("deployment_check", "--env-file", "no-such-file.env")
        self.assertEqual(caught.exception.code, 2)
