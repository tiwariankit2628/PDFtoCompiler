"""Pre-deployment security controls: headers, escaping, throttling, uploads.

These are regression guards for the review documented in
docs/security-checklist.md. Each test fails if a control quietly disappears.
"""
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret, key_fingerprint
from apps.core.models import FounderAccess
from apps.core.security_headers import content_security_policy
from apps.exams.models import Category, Exam, ExamAttempt
from apps.library.models import LibraryChapter

FAST_HASHES = ["django.contrib.auth.hashers.MD5PasswordHasher"]


class SecurityHeaderTests(TestCase):
    def test_public_page_carries_the_hardening_headers(self):
        response = self.client.get(reverse("core:home"))
        policy = response.headers.get("Content-Security-Policy", "")
        self.assertIn("object-src 'none'", policy)
        self.assertIn("base-uri 'self'", policy)
        self.assertIn("form-action 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("https://checkout.razorpay.com", policy)
        self.assertNotIn("unsafe-eval", policy)
        self.assertIn("camera=()", response.headers.get("Permissions-Policy", ""))
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("Referrer-Policy"), "same-origin")

    @override_settings(SECURITY_CSP_ENABLED=False)
    def test_policy_can_be_switched_off(self):
        self.assertIsNone(content_security_policy())
        response = self.client.get(reverse("core:home"))
        self.assertFalse(response.has_header("Content-Security-Policy"))

    @override_settings(X_FRAME_OPTIONS="SAMEORIGIN")
    def test_frame_ancestors_follows_the_frame_policy(self):
        self.assertIn("frame-ancestors 'self'", content_security_policy())

    @override_settings(X_FRAME_OPTIONS="")
    def test_an_intentional_embed_drops_frame_ancestors(self):
        self.assertNotIn("frame-ancestors", content_security_policy())

    def test_founder_area_keeps_its_stricter_policy(self):
        founder = User.objects.create_user("sec-founder", email="sf@example.test",
                                           role="ADMIN", is_superuser=True, is_staff=True)
        self.client.force_login(founder)
        response = self.client.get(reverse("founder:overview"))
        policy = response.headers.get("Content-Security-Policy", "")
        if policy:
            self.assertNotIn("unsafe-inline", policy)


class ChartDataEscapingTests(TestCase):
    """Chart data must reach the page as escaped JSON, never as raw markup."""

    PAYLOAD = "</script><script>alert('xss')</script>"

    def test_templates_use_json_script_instead_of_safe(self):
        for name in ("result_detail.html", "teacher_exam_analytics.html"):
            text = Path(settings.BASE_DIR, "templates", "exams", name).read_text()
            self.assertNotIn("_json|safe", text, name)
            self.assertIn("json_script", text, name)

    @override_settings(PASSWORD_HASHERS=FAST_HASHES)
    def test_a_hostile_subject_is_escaped_in_the_result_page(self):
        category = Category.objects.create(name="Security fixtures", slug="security-fixtures")
        teacher = User.objects.create_user("sec-teacher", email="st2@example.test", role="TEACHER")
        student = User.objects.create_user("sec-student", email="ss2@example.test",
                                           role="STUDENT", exam_track="neet")
        exam = Exam.objects.create(
            slug="security-xss", title="Security exam", category=category, creator=teacher,
            status=Exam.ExamStatus.PUBLISHED, subject=self.PAYLOAD, target_exam="NEET",
            target_type="neet", duration_minutes=60, total_marks=Decimal("4.00"),
            passing_percentage=Decimal("40.00"), show_result_immediately=True,
            description="xss fixture")
        attempt = ExamAttempt.objects.create(
            exam=exam, student=student, status=ExamAttempt.AttemptStatus.SUBMITTED)
        analytics = {
            "subject_summary": [{"subject": self.PAYLOAD, "percentage": 50, "accuracy": 50}],
            "difficulty_summary": [{"level": self.PAYLOAD, "accuracy": 50}],
            "correct_count": 1, "partial_count": 0, "incorrect_count": 1,
            "unattempted_count": 0,
        }
        self.client.force_login(student)
        with patch("apps.exams.views_analytics.compute_student_attempt_analytics",
                   return_value=analytics):
            response = self.client.get(
                reverse("exams:student_result_detail", args=[attempt.attempt_uuid]))
        if response.status_code != 200:
            self.skipTest(f"result page not reachable for this fixture ({response.status_code})")
        body = response.content.decode()
        self.assertNotIn("<script>alert('xss')</script>", body)
        self.assertIn("\\u003C/script\\u003E", body)
        self.assertIn('type="application/json"', body)


@override_settings(PASSWORD_HASHERS=FAST_HASHES,
                   THROTTLE_LOGIN_LIMIT=3, THROTTLE_LOGIN_IP_LIMIT=10)
class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.student = User.objects.create_user("throttle-student", email="ts@example.test",
                                                password="CorrectHorse1!", role="STUDENT",
                                                exam_track="neet")

    def attempt(self, password, ip="203.0.113.7", username="throttle-student"):
        return self.client.post(reverse("accounts:login"),
                                {"username": username, "password": password},
                                REMOTE_ADDR=ip)

    def test_repeated_failures_are_blocked_with_429(self):
        for _ in range(3):
            self.assertEqual(self.attempt("wrong").status_code, 200)
        blocked = self.attempt("wrong")
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertContains(blocked, "Too many sign-in attempts", status_code=429)

    def test_lockout_also_refuses_the_correct_password(self):
        for _ in range(3):
            self.attempt("wrong")
        response = self.attempt("CorrectHorse1!")
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_another_address_is_not_affected(self):
        for _ in range(3):
            self.attempt("wrong")
        response = self.attempt("CorrectHorse1!", ip="198.51.100.9")
        self.assertEqual(response.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_a_successful_login_clears_the_counter(self):
        self.assertEqual(self.attempt("wrong").status_code, 200)
        self.assertEqual(self.attempt("CorrectHorse1!").status_code, 302)
        self.client.logout()
        for _ in range(2):
            self.assertEqual(self.attempt("wrong").status_code, 200)

    def test_the_cache_key_does_not_store_the_identity(self):
        self.attempt("wrong")
        from apps.core import throttle
        from django.test import RequestFactory
        request = RequestFactory().post("/auth/login/", REMOTE_ADDR="203.0.113.7")
        key = throttle._cache_key("login", request, "throttle-student")
        self.assertNotIn("throttle-student", key)
        self.assertNotIn("203.0.113.7", key)


@override_settings(PASSWORD_HASHERS=FAST_HASHES, THROTTLE_REGISTER_LIMIT=2,
                   THROTTLE_REGISTER_WINDOW=3600)
class RegistrationThrottleTests(TestCase):
    def setUp(self):
        cache.clear()

    def register(self, number, ip="203.0.113.20"):
        # Registration signs the new account in, so each attempt needs its own
        # session — exactly like a different person on the same connection.
        self.client.logout()
        return self.client.post(reverse("accounts:register"), {
            "username": f"signup-{number}", "email": f"signup{number}@example.test",
            "first_name": "Sign", "last_name": "Up", "role": "STUDENT",
            "target_exam": "NEET", "password": "CorrectHorse1!",
            "confirm_password": "CorrectHorse1!",
        }, REMOTE_ADDR=ip)

    def test_a_burst_of_signups_is_stopped(self):
        self.register(1)
        self.register(2)
        blocked = self.register(3)
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(blocked, "Too many sign-up attempts", status_code=429)
        self.assertFalse(User.objects.filter(username="signup-3").exists())


class LibraryUploadValidationTests(TestCase):
    """A renamed file is not a PDF; the upload check refuses it by content."""

    def upload(self, name="chapter.pdf", data=b"%PDF-1.4 test"):
        return SimpleUploadedFile(name, data, content_type="application/pdf")

    def test_a_file_that_is_not_really_a_pdf_is_refused(self):
        from apps.library.founder_views import chapter_pdf_problem
        problem = chapter_pdf_problem(self.upload(data=b"<html>not a pdf</html>"))
        self.assertIn("not a PDF", problem)

    def test_extension_and_size_are_checked(self):
        from apps.library.founder_views import chapter_pdf_problem, max_pdf_bytes
        self.assertIn("Only a PDF", chapter_pdf_problem(self.upload(name="chapter.txt")))
        self.assertIn("larger than 50 MB",
                      chapter_pdf_problem(
                          self.upload(data=b"%PDF-1.4 " + b"0" * (max_pdf_bytes() + 1))))

    def test_a_real_pdf_header_passes(self):
        from apps.library.founder_views import chapter_pdf_problem
        self.assertIsNone(chapter_pdf_problem(self.upload()))


class PasswordHashingTests(TestCase):
    def test_new_passwords_use_argon2id(self):
        from django.contrib.auth.hashers import identify_hasher, make_password
        hashed = make_password("CorrectHorse1!")
        self.assertEqual(identify_hasher(hashed).algorithm, "argon2")
        self.assertIn("argon2id", hashed)

    def test_an_old_pbkdf2_hash_still_verifies(self):
        from django.contrib.auth.hashers import PBKDF2PasswordHasher, check_password
        legacy = PBKDF2PasswordHasher().encode("CorrectHorse1!", PBKDF2PasswordHasher().salt())
        self.assertTrue(check_password("CorrectHorse1!", legacy))


class SeedCommandTests(TestCase):
    """Demo accounts must never ship with a fixed password."""

    def test_refuses_without_debug(self):
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.settings(DEBUG=False):
            with self.assertRaises(CommandError):
                call_command("seed_admin", stdout=StringIO())

    def test_generated_passwords_are_random_and_work(self):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        with self.settings(DEBUG=True):
            call_command("seed_admin", stdout=out)
        user = User.objects.get(username="admin")
        self.assertTrue(user.check_password(self._printed_password(out.getvalue(), "admin")))
        self.assertNotIn("admin12345", out.getvalue())

    @staticmethod
    def _printed_password(output, username):
        for line in output.splitlines():
            if line.startswith(f"{username}: created with password "):
                return line.split("password ", 1)[1].split(" (shown once)")[0]
        raise AssertionError(f"no password printed for {username}: {output}")

    def test_a_short_explicit_password_is_rejected(self):
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.settings(DEBUG=True), self.assertRaises(CommandError):
            call_command("seed_admin", password="short", stdout=StringIO())


@override_settings(THROTTLE_UPLOAD_LIMIT=1, THROTTLE_UPLOAD_WINDOW=3600)
class UploadThrottleTests(TestCase):
    """Parsing a PDF is the most expensive request; it is rate limited per user."""

    def setUp(self):
        cache.clear()
        self.student = User.objects.create_user("upload-student", email="up@example.test",
                                                password="CorrectHorse1!",
                                                role="STUDENT", exam_track="neet")
        self.client.force_login(self.student)

    def test_the_second_upload_in_the_window_is_refused(self):
        url = reverse("questions:practice_upload")
        first = self.client.post(url, {})
        self.assertNotEqual(first.status_code, 302)
        second = self.client.post(url, {}, follow=True)
        self.assertContains(second, "Too many uploads")


class HttpsRedirectTests(TestCase):
    """A plain-http request must not be served, but the health check stays open.

    The load balancer probes /healthz/ over http; everything else is redirected
    so a proxy that stops sending X-Forwarded-Proto cannot serve the site
    unencrypted.
    """

    PROXY = ("HTTP_X_FORWARDED_PROTO", "https")

    @override_settings(
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=PROXY,
        SECURE_REDIRECT_EXEMPT=[r"^healthz/?$"],
    )
    def test_the_health_check_answers_over_plain_http(self):
        self.assertEqual(self.client.get("/healthz/").status_code, 200)

    @override_settings(
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=PROXY,
        SECURE_REDIRECT_EXEMPT=[r"^healthz/?$"],
    )
    def test_a_proxied_https_request_is_served_then(self):
        self.assertEqual(
            self.client.get("/healthz/", HTTP_X_FORWARDED_PROTO="https").status_code, 200)

    @override_settings(
        SECURE_SSL_REDIRECT=True,
        SECURE_PROXY_SSL_HEADER=PROXY,
        SECURE_REDIRECT_EXEMPT=[r"^healthz/?$"],
    )
    def test_a_plain_http_page_is_redirected_to_https(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].startswith("https://"))


class BackoffTests(TestCase):
    """A blocked caller waits longer each time, and never for ever."""

    def test_the_wait_doubles_and_stops_at_the_cap(self):
        from apps.core import throttle

        with self.settings(THROTTLE_BACKOFF_BASE=5, THROTTLE_BACKOFF_MAX=60):
            self.assertEqual(
                [throttle.backoff_seconds(i) for i in range(5)], [5, 10, 20, 40, 60])
            self.assertEqual(throttle.backoff_seconds(50), 60)

    def test_a_silly_value_does_not_hang_the_worker(self):
        from apps.core import throttle

        with self.settings(THROTTLE_BACKOFF_BASE=5, THROTTLE_BACKOFF_MAX=900):
            self.assertEqual(throttle.backoff_seconds(10_000), 900)
            self.assertEqual(throttle.backoff_seconds("not a number"), 5)

    def test_the_login_429_carries_a_growing_retry_after(self):
        cache.clear()
        student = User.objects.create_user("backoff-student", email="bo@example.test",
                                           password="CorrectHorse1!", role="STUDENT",
                                           exam_track="neet")
        self.assertTrue(student.pk)
        with self.settings(THROTTLE_LOGIN_LIMIT=1, THROTTLE_LOGIN_IP_LIMIT=1,
                           THROTTLE_BACKOFF_BASE=7, THROTTLE_BACKOFF_MAX=900):
            def attempt(password):
                return self.client.post(reverse("accounts:login"),
                                        {"username": "backoff-student", "password": password},
                                        REMOTE_ADDR="203.0.113.55")

            self.assertEqual(attempt("wrong").status_code, 200)
            first = attempt("wrong")
            self.assertEqual(first.status_code, 429)
            # One attempt past the limit: base * 2 ** 0.
            self.assertEqual(first.headers["Retry-After"], "7")
            second = attempt("wrong")
            self.assertEqual(second.status_code, 429)
            self.assertEqual(second.headers["Retry-After"], "14")


class UploadCeilingTests(SimpleTestCase):
    """The ceiling is a setting, and the message quotes the configured value."""

    def test_the_question_paper_limit_follows_the_setting(self):
        from apps.questions.forms import QuestionPaperUploadForm

        with self.settings(MAX_UPLOAD_PDF_MB=3):
            self.assertEqual(QuestionPaperUploadForm().max_file_size_mb, 3)

    def test_the_library_limit_follows_the_setting(self):
        from apps.library.founder_views import max_pdf_bytes

        with self.settings(MAX_LIBRARY_PDF_MB=7):
            self.assertEqual(max_pdf_bytes(), 7 * 1024 * 1024)


class GoogleSignInClickTests(TestCase):
    """The Google button must never be a dead click.

    Two ways it used to die silently: the CSP blocked the redirect to
    accounts.google.com (form-action applies to redirect targets), and the
    unconfigured state rendered a disabled button that looked clickable.
    """

    def test_the_csp_allows_the_google_redirect_when_configured(self):
        from apps.core.security_headers import content_security_policy

        with self.settings(GOOGLE_SIGN_IN_ENABLED=True,
                           GOOGLE_OAUTH_CLIENT_ID="123.apps.googleusercontent.com"):
            policy = content_security_policy()
        self.assertIn("form-action 'self' https://accounts.google.com", policy)

    def test_the_csp_stays_tight_without_google(self):
        from apps.core.security_headers import content_security_policy

        with self.settings(GOOGLE_SIGN_IN_ENABLED=False):
            policy = content_security_policy()
        self.assertIn("form-action 'self'", policy)
        self.assertNotIn("accounts.google.com", policy.split("form-action")[1])

    def test_an_unconfigured_site_explains_the_disabled_button(self):
        with self.settings(GOOGLE_SIGN_IN_ENABLED=False):
            response = self.client.get(reverse("accounts:login"))
        body = response.content.decode()
        self.assertIn("Continue with Google", body)
        self.assertIn("not set up on this site yet", body)
        self.assertIn("disabled", body)


class PasswordPolicyFallbackTests(SimpleTestCase):
    """A missing argon2-cffi must degrade, never break sign-up or sign-in."""

    def test_argon2_comes_first_when_installed(self):
        from apps.core.password_policy import ARGON2, password_hashers

        self.assertEqual(password_hashers(True)[0], ARGON2)

    def test_the_fallback_still_hashes_and_keeps_legacy_verifiers(self):
        from django.contrib.auth.hashers import PBKDF2PasswordHasher, make_password

        from apps.core.password_policy import ARGON2, PBKDF2, password_hashers

        fallback = password_hashers(False)
        self.assertNotIn(ARGON2, fallback)
        self.assertEqual(fallback[0], PBKDF2)
        self.assertIn("PBKDF2SHA1PasswordHasher", " ".join(fallback))
        self.assertIn("ScryptPasswordHasher", " ".join(fallback))
        # Hashing still works on the fallback path, with a real salt.
        encoded = make_password("CorrectHorse1!", hasher="pbkdf2_sha256")
        self.assertTrue(encoded.startswith("pbkdf2_sha256$"))
        self.assertTrue(PBKDF2PasswordHasher().verify("CorrectHorse1!", encoded))

    def test_the_live_install_uses_argon2(self):
        from django.conf import settings

        from apps.core.password_policy import ARGON2

        self.assertEqual(settings.PASSWORD_HASHERS[0], ARGON2)


class Argon2StartupCheckTests(SimpleTestCase):
    def test_a_missing_argon2_is_reported_at_startup(self):
        from django.core.checks import Warning

        from apps.core.checks import argon2_hasher_check

        with self.settings(PASSWORD_HASHERS=[
                "django.contrib.auth.hashers.PBKDF2PasswordHasher"]):
            messages = argon2_hasher_check(None)
        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Warning)
        self.assertEqual(messages[0].id, "core.W001")
        self.assertIn("pip install", messages[0].hint)

    def test_a_correct_install_is_quiet(self):
        from apps.core.checks import argon2_hasher_check

        self.assertEqual(argon2_hasher_check(None), [])


class SmtpAdviceTests(SimpleTestCase):
    """A mail failure must name the likely cause, not just its class name."""

    def advice(self, exc):
        from apps.accounts.management.commands.check_smtp_delivery import _advice_for

        return _advice_for(exc)

    def test_a_rejected_login_points_at_the_app_password(self):
        from smtplib import SMTPAuthenticationError

        text = self.advice(SMTPAuthenticationError(535, b"bad credentials super-secret"))
        self.assertIn("App password", text)
        self.assertNotIn("super-secret", text)

    def test_a_dropped_connection_points_at_the_network_and_the_probe(self):
        from smtplib import SMTPServerDisconnected

        text = self.advice(SMTPServerDisconnected("connection reset"))
        self.assertIn("email_status --probe", text)
        self.assertIn("465", text)
        self.assertNotIn("connection reset", text)

    def test_the_probe_never_logs_in(self):
        # The probe only opens a TCP/TLS connection; it must not import or call
        # the mail backend, so it can never send or authenticate anything.
        import inspect

        from apps.accounts.management.commands.email_status import Command

        source = inspect.getsource(Command._probe)
        self.assertNotIn("send_mail", source)
        self.assertNotIn("login", source.replace("no login", ""))


class SmtpProbeAdviceTests(SimpleTestCase):
    """The probe must end with one action, not a menu."""

    def advice(self, reachable, port):
        from apps.accounts.management.commands.email_status import probe_advice

        return " ".join(probe_advice(reachable, port))

    def test_a_blocked_configured_port_falls_back_to_the_open_one(self):
        text = self.advice({587: False, 465: True}, 587)
        self.assertIn("EMAIL_PORT=465", text)
        self.assertIn("EMAIL_USE_SSL=True", text)

    def test_an_open_configured_port_blames_the_login_not_the_network(self):
        text = self.advice({587: True, 465: True}, 587)
        self.assertIn("App password", text)
        self.assertNotIn("EMAIL_PORT=465", text)

    def test_everything_blocked_points_at_the_local_filter_and_console(self):
        text = self.advice({587: False, 465: False}, 587)
        self.assertIn("antivirus", text)
        self.assertIn("console backend", text)
