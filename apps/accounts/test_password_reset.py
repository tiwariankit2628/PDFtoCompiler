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


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_BASE_URL="https://learn.example.test",
    DEFAULT_FROM_EMAIL="PARIKSHARA <pariksharasupport@gmail.com>",
    PASSWORD_RESET_TIMEOUT=24 * 60 * 60,
    ALLOWED_HOSTS=["testserver"],
)
class SignInAfterResetTests(TestCase):
    """The reported loop: reset the password, then sign in with that password."""

    def setUp(self):
        cache.clear()
        mail.outbox.clear()

    def tearDown(self):
        cache.clear()

    def reset_link(self, email):
        response = self.client.post(reverse("accounts:password_reset"), {"email": email},
                                    HTTP_HOST="testserver")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1, "a reset link should have been mailed")
        link = re.search(r"https://learn\.example\.test\S+", mail.outbox[0].body).group(0)
        path = urlsplit(link).path
        opened = self.client.get(path, HTTP_HOST="testserver")
        path = opened.url if opened.status_code == 302 else path
        self.client.get(path, HTTP_HOST="testserver")
        return path

    def set_password(self, path, password):
        response = self.client.post(path, {"new_password1": password, "new_password2": password},
                                    HTTP_HOST="testserver")
        self.assertRedirects(response, reverse("accounts:password_reset_complete"))

    def sign_in(self, identity, password):
        return self.client.post(reverse("accounts:login"),
                                {"username": identity, "password": password},
                                HTTP_HOST="testserver")

    def test_a_google_created_account_can_set_a_password_and_then_sign_in(self):
        from .models import GoogleIdentity
        user = User.objects.create_user(username="googlestudent", email="google@example.test")
        user.set_unusable_password()
        user.save()
        GoogleIdentity.objects.create(user=user, subject="google-subject-1")

        self.set_password(self.reset_link("google@example.test"), "ChosenPassword123!")
        user.refresh_from_db()
        self.assertTrue(user.check_password("ChosenPassword123!"))

        response = self.sign_in("google@example.test", "ChosenPassword123!")
        self.assertRedirects(response, reverse("core:dashboard_router"), fetch_redirect_response=False)

    def test_signing_in_with_the_email_reaches_an_account_named_differently(self):
        User.objects.create_user(username="studious", email="studious@example.test",
                                 password="SomePassword123!")
        response = self.sign_in("STUDIOUS@example.test", "SomePassword123!")
        self.assertRedirects(response, reverse("core:dashboard_router"), fetch_redirect_response=False)

    def test_two_accounts_on_the_same_address_do_not_break_sign_in(self):
        older = User.objects.create_user(username="older", email="same@example.test",
                                         password="OlderPassword123!")
        User.objects.create_user(username="newer", email="Same@Example.Test",
                                 password="NewerPassword123!")
        response = self.sign_in("same@example.test", "OlderPassword123!")
        self.assertRedirects(response, reverse("core:dashboard_router"), fetch_redirect_response=False)
        self.assertEqual(response.wsgi_request.user.pk, older.pk)

    def test_a_google_account_is_told_why_its_password_cannot_work(self):
        from .models import GoogleIdentity
        user = User.objects.create_user(username="googleonly", email="only@example.test")
        user.set_unusable_password()
        user.save()
        GoogleIdentity.objects.create(user=user, subject="google-subject-2")
        page = self.sign_in("only@example.test", "Anything123!")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "created with Google")
        self.assertContains(page, "Invalid username/email or password")

    def test_a_deactivated_account_is_told_so(self):
        user = User.objects.create_user(username="gone", email="gone@example.test",
                                        password="SomePassword123!")
        user.is_active = False
        user.save()
        page = self.sign_in("gone@example.test", "SomePassword123!")
        self.assertContains(page, "deactivated")

    def test_an_unknown_address_keeps_the_plain_message(self):
        page = self.sign_in("nobody@example.test", "Anything123!")
        self.assertContains(page, "Invalid username/email or password")
        self.assertNotContains(page, "deactivated")
        self.assertNotContains(page, "created with Google")

    def test_wrong_password_for_a_normal_account_keeps_the_plain_message(self):
        User.objects.create_user(username="normal", email="normal@example.test",
                                 password="RightPassword123!")
        page = self.sign_in("normal@example.test", "WrongPassword123!")
        self.assertContains(page, "Invalid username/email or password")
        self.assertNotContains(page, "created with Google")


class CheckLoginCommandTests(TestCase):
    """The read-only command the founder runs on the server while a student waits."""

    def run_command(self, identity):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command("check_login", identity, stdout=out)
        return out.getvalue()

    def test_it_names_a_google_only_account(self):
        from .models import GoogleIdentity
        user = User.objects.create_user(username="gs", email="gs@example.test")
        user.set_unusable_password()
        user.save()
        GoogleIdentity.objects.create(user=user, subject="google-subject-3")
        output = self.run_command("gs@example.test")
        self.assertIn("has a usable password: False", output)
        self.assertIn("Google-only", output)

    def test_it_names_a_deactivated_account(self):
        user = User.objects.create_user(username="off", email="off@example.test",
                                        password="SomePassword123!")
        user.is_active = False
        user.save()
        self.assertIn("Deactivated", self.run_command("off@example.test"))

    def test_it_says_when_nothing_matches(self):
        self.assertIn("No account matches", self.run_command("nobody@example.test"))


class SetUserPasswordCommandTests(TestCase):
    """The server-side unblock when a person cannot get through the reset flow."""

    def setUp(self):
        self.user = User.objects.create_user(username="aditya456", email="kaamfaltu52@gmail.com",
                                             password="Forgotten123!")

    def run_command(self, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command("set_user_password", *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_it_sets_a_password_that_then_signs_in(self):
        self.run_command("kaamfaltu52@gmail.com", "--password", "FreshPassword123!")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("FreshPassword123!"))
        response = self.client.post(reverse("accounts:login"),
                                    {"username": "kaamfaltu52@gmail.com",
                                     "password": "FreshPassword123!"},
                                    HTTP_HOST="testserver")
        self.assertRedirects(response, reverse("core:dashboard_router"),
                             fetch_redirect_response=False)

    def test_it_never_prints_the_password(self):
        output = self.run_command("aditya456", "--password", "FreshPassword123!")
        self.assertNotIn("FreshPassword123!", output)

    def test_it_refuses_a_weak_password_and_changes_nothing(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_command("aditya456", "--password", "123")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Forgotten123!"))

    def test_it_refuses_an_unknown_account(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_command("nobody@example.test", "--password", "FreshPassword123!")

    def test_it_warns_when_the_account_is_deactivated(self):
        self.user.is_active = False
        self.user.save()
        output = self.run_command("aditya456", "--password", "FreshPassword123!")
        self.assertIn("deactivated", output)


class SignInRefusalLogTests(TestCase):
    """A refused sign-in must leave a reason in the server log."""

    def test_the_reason_is_logged_without_the_password(self):
        User.objects.create_user(username="plain", email="plain@example.test",
                                 password="RightPassword123!")
        with self.assertLogs("apps.accounts.views", level="INFO") as captured:
            self.client.post(reverse("accounts:login"),
                             {"username": "plain@example.test", "password": "WrongPassword123!"},
                             HTTP_HOST="testserver")
        joined = "\n".join(captured.output)
        self.assertIn("Sign-in refused", joined)
        self.assertIn("wrong-password", joined)
        self.assertNotIn("WrongPassword123!", joined)

    def test_a_google_only_account_logs_its_own_reason(self):
        from .models import GoogleIdentity
        user = User.objects.create_user(username="gonly", email="gonly@example.test")
        user.set_unusable_password()
        user.save()
        GoogleIdentity.objects.create(user=user, subject="google-subject-log")
        with self.assertLogs("apps.accounts.views", level="INFO") as captured:
            self.client.post(reverse("accounts:login"),
                             {"username": "gonly@example.test", "password": "Anything123!"},
                             HTTP_HOST="testserver")
        self.assertIn("no-password", "\n".join(captured.output))
