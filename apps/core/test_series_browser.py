"""Synthetic founder-to-student authoring in real Chromium over local HTTPS."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest import skipUnless

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.test_google_browser import LocalTLSProxy
from apps.core.founder_security import encrypt_secret
from apps.core.models import FounderAccess
from apps.exams.models import TestSeries
from apps.questions.test_jee_main_workflow import jee_style_pdf


@skipUnless(os.environ.get("RUN_BROWSER_E2E") == "1", "Optional Chromium series workflow")
@override_settings(DEBUG=True, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
                   SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
                   SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
                   ALLOW_TEST_PAYMENT_CREDITS=False, RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="")
class SeriesBrowserTests(StaticLiveServerTestCase):
    def test_founder_reviews_and_publishes_private_papers_then_student_starts(self):
        if not shutil.which("node") or not os.environ.get("CHROMIUM_PATH"):
            self.fail("Set CHROMIUM_PATH and install tests/browser dependencies first.")
        password = "SyntheticBrowserSeriesPassword987!"
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        key = Fernet.generate_key().decode()
        with tempfile.TemporaryDirectory(prefix="series-browser-") as root, override_settings(
                FOUNDER_TOTP_ENCRYPTION_KEY=key, MEDIA_ROOT=os.path.join(root, "media"),
                PRIVATE_PRACTICE_ROOT=os.path.join(root, "private")):
            owner = User.objects.create_superuser("browser-series-founder", "browser-series-founder@example.test", password)
            student = User.objects.create_user("browser-series-student", "browser-series-student@example.test", password,
                                               role="STUDENT", exam_track="jee")
            neet = User.objects.create_user("browser-series-neet", "browser-series-neet@example.test", password,
                                            role="STUDENT", exam_track="neet")
            FounderAccess.objects.create(user=owner, is_enabled=True, encrypted_totp_secret=encrypt_secret(secret))
            pdf = Path(root) / "synthetic-series.pdf"
            pdf.write_bytes(jee_style_pdf())
            proxy = LocalTLSProxy(self.live_server_url, root)
            self.addCleanup(proxy.close)
            data = {"base": proxy.origin, "password": password, "secret": secret, "owner": owner.username,
                    "student": student.username, "neet": neet.username, "pdf": str(pdf),
                    "login": reverse("accounts:login"), "verify": reverse("founder:verify"),
                    "series_create": reverse("founder:series_create"), "catalog": reverse("exams:series")}
            env = os.environ.copy()
            env["SERIES_BROWSER_DATA"] = json.dumps(data)
            script = Path(settings.BASE_DIR) / "tests" / "browser" / "series-founder-smoke.cjs"
            result = subprocess.run(["node", str(script)], env=env, text=True, capture_output=True, timeout=240)
            self.assertEqual(result.returncode, 0, f"Series browser test failed:\n{result.stdout}\n{result.stderr}")
            self.assertIn("SERIES_BROWSER_OK", result.stdout)
            series = TestSeries.objects.get(title="Synthetic browser chapters")
            self.assertTrue(series.is_active)
            self.assertEqual(series.slots.filter(exam__isnull=False, source_paper__isnull=False).count(), 2)
            first = series.slots.get(position=1)
            self.assertEqual(first.source_paper.extracted_questions.get(question_number=1).question_text,
                             r"Browser reviewed: which value equals $\frac{4}{1}$?")
            self.assertGreaterEqual(first.source_paper.extracted_questions.get(question_number=1).figures.count(), 1)
            attempt = first.exam.attempts.get(student=student)
            self.assertEqual(attempt.status, "submitted")
            self.assertEqual(first.exam.attempts.filter(student=student).count(), 1)
            self.assertFalse(first.exam.attempts.filter(student=neet).exists())
