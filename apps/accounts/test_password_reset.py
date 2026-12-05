"""Password reset: branded mail, host-safe links, throttling and a working loop."""
import re
from urllib.parse import urlsplit

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import User


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_BASE_URL="https://learn.example.test",
    DEFAULT_FROM_EMAIL="PARIKSHARA <pariksharasupport@gmail.com>",
    PASSWORD_RESET_TIMEOUT=24 * 60 * 60,
    ALLOWED_HOSTS=["testserver", "evil.example"],
)
class PasswordResetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="resetstudent", email="reset@example.test",
            password="OldPassword123!", role="STUDENT",
        )

    def tearDown(self):
        cache.clear()

    def request_reset(self, email="reset@example.test", host="testserver"):
        return self.client.post(reverse("accounts:password_reset"), {"email": email}, HTTP_HOST=host)

    def test_mail_is_branded_and_the_link_ignores_the_host_header(self):
        self.request_reset(host="evil.example")  # a spoofed Host header
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn("PARIKSHARA", message.subject)
        self.assertIn("PARIKSHARA", message.body)
        self.assertIn("pariksharasupport@gmail.com", message.body)
        self.assertNotIn("evil.example", message.body)
        self.assertIn("https://learn.example.test/auth/reset/", message.body)

    def test_the_full_reset_loop_works_once(self):
        self.request_reset()
        link = re.search(r"https://learn\.example\.test\S+", mail.outbox[0].body).group(0)
        path = urlsplit(link).path

        # Django redirects the bare token to a session-scoped URL ("set-password").
        first = self.client.get(path)
        self.assertIn(first.status_code, (200, 302))
        confirm_path = first.url if first.status_code == 302 else path
        page = self.client.get(confirm_path)
        self.assertEqual(page.status_code, 200)

        response = self.client.post(confirm_path, {
            "new_password1": "NewPassword123!",
            "new_password2": "NewPassword123!",
        })
        self.assertRedirects(response, reverse("accounts:password_reset_complete"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewPassword123!"))

        # The same link is spent: the page renders an invalid-link notice.
        spent = self.client.get(confirm_path)
        self.assertFalse(spent.context["validlink"])

    def test_every_reset_page_uses_the_branded_shell(self):
        pages = {
            "accounts:password_reset": None,
            "accounts:password_reset_done": None,
            "accounts:password_reset_complete": None,
        }
        for name in pages:
            with self.subTest(page=name):
                body = self.client.get(reverse(name)).content.decode()
                self.assertIn("auth-shell", body)
                self.assertIn("auth-aside--reset", body)
                self.assertIn("PARIKSHARA", body)
        # The confirmation page renders the shell even for a dead token.
        invalid = self.client.get(reverse("accounts:password_reset_confirm",
                                           kwargs={"uidb64": "MQ", "token": "bad-token"}))
        self.assertContains(invalid, "auth-aside--reset")
        self.assertContains(invalid, "expired")

    def test_a_second_request_is_throttled_for_a_minute(self):
        self.request_reset()
        second = self.request_reset()
        self.assertEqual(second.status_code, 200)
        self.assertContains(second, "wait a minute")
        self.assertEqual(len(mail.outbox), 1)

    def test_unknown_address_does_not_reveal_anything(self):
        response = self.request_reset(email="nobody@example.test")
        self.assertRedirects(response, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(EMAIL_DAILY_LIMIT=1)
    def test_reset_mail_stops_when_the_daily_budget_is_gone(self):
        from .verification import record_sent_message
        record_sent_message()
        self.request_reset()
        self.assertEqual(len(mail.outbox), 0)
