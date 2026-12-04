"""The deploy scripts and server files must stay syntactically valid and complete."""
import shutil
import subprocess
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
SCRIPTS = ["deploy/bootstrap.sh", "deploy/deploy.sh", "deploy/rollback.sh"]


class DeployAssetTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bash = shutil.which("bash")

    def test_shell_scripts_parse(self):
        if not self.bash:
            self.skipTest("bash is not available")
        for script in SCRIPTS:
            with self.subTest(script=script):
                result = subprocess.run([self.bash, "-n", str(ROOT / script)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_files_a_deploy_depends_on_exist(self):
        for name in ("deploy/systemd/parikshara.service",
                     "deploy/systemd/parikshara-celery.service",
                     "deploy/systemd/parikshara-beat.service",
                     "deploy/nginx/parikshara.conf",
                     "deploy/env.production.example",
                     "Procfile",
                     "docs/server-setup.md",
                     "docs/release-process.md"):
            with self.subTest(name=name):
                self.assertTrue((ROOT / name).is_file(), f"{name} is missing")

    def test_the_production_template_carries_the_required_switches(self):
        template = (ROOT / "deploy/env.production.example").read_text(encoding="utf-8")
        for line in ("DEBUG=False", "DB_ENGINE=postgres", "PUBLIC_BASE_URL=https://",
                     "ALLOW_TEST_PAYMENT_CREDITS=False", "TRUST_PROXY_HTTPS=True",
                     "FOUNDER_TOTP_ENCRYPTION_KEY=", "EMAIL_DAILY_LIMIT=450"):
            with self.subTest(line=line):
                self.assertIn(line, template)

    def test_the_web_unit_runs_gunicorn_from_the_shared_venv(self):
        unit = (ROOT / "deploy/systemd/parikshara.service").read_text(encoding="utf-8")
        self.assertIn("/var/www/parikshara/shared/venv/bin/gunicorn", unit)
        self.assertIn("config.wsgi:application", unit)
        self.assertIn("127.0.0.1:8001", unit)

    def test_the_release_docs_name_the_safety_commands(self):
        docs = (ROOT / "docs/release-process.md").read_text(encoding="utf-8")
        for command in ("deploy.sh", "rollback.sh", "smoke_test", "migrate --plan"):
            with self.subTest(command=command):
                self.assertIn(command, docs)

    def test_the_bootstrap_script_never_echoes_a_secret(self):
        script = (ROOT / "deploy/bootstrap.sh").read_text(encoding="utf-8")
        self.assertIn("read -rsp", script)          # the mail password prompt is silent
        self.assertNotIn("echo $SECRET_KEY", script)
        self.assertNotIn("echo $TOTP_KEY", script)
