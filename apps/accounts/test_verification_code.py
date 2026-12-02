"""The six-digit code that travels with the verification link.

A code exists because a link is a single point of failure on a phone: mail apps
strip or mask it, the student reads the mail on a different device, or the link
points at a local origin that does not open anywhere else.
"""
import re
from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import User
from .verification import (code_attempts_allowed, code_lifetime, normalise_code,
                           send_verification, verification_code)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_BASE_URL="https://learn.example.test",
    DEFAULT_FROM_EMAIL="sender@example.test",
    EMAIL_VERIFICATION_RESEND_SECONDS=60,
    EMAIL_VERIFICATION_CODE_MAX_AGE=900,
    EMAIL_VERIFICATION_CODE_ATTEMPTS=5,
)
class VerificationCodeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="codelearner", email="code@example.test",
            password="StrongPassword123!", role="STUDENT", exam_track="neet",
        )
        self.user.verification_required = True
        self.user.is_verified = False
        self.user.save(update_fields=["verification_required", "is_verified"])
        self.assertTrue(self.client.login(username="codelearner", password="StrongPassword123!"))

    def issue(self):
        """Send the email the way registration does and return the fresh code."""
        self.user.verification_sent_at = None
        self.user.save(update_fields=["verification_sent_at"])
        self.assertEqual(send_verification(self.user), "sent")
        self.user.refresh_from_db()
        return verification_code(self.user)

    def submit(self, code):
        return self.client.post(reverse("accounts:verification_code"), {"code": code})

    def pending_page(self):
        return self.client.get(reverse("accounts:verification_pending"))

    def test_the_email_carries_a_six_digit_code_that_verifies_the_account(self):
        code = self.issue()
        self.assertRegex(code, r"^\d{6}$")
        message = mail.outbox[-1]
        self.assertIn(code, message.subject)
        self.assertIn(code, message.body)
        self.assertIn("verification code is " + code, message.body)
        self.assertIn("https://learn.example.test/", message.body)  # the link is still there
        self.assertContains(self.pending_page(), "Enter the six-digit code")
        self.assertContains(self.pending_page(), 'autocomplete="one-time-code"')
        self.assertContains(self.pending_page(), 'inputmode="numeric"')

        response = self.submit(code)
        self.assertRedirects(response, reverse("core:dashboard_router"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)
        # The gate is gone: the next page is no longer the pending page.
        self.assertEqual(self.client.get(reverse("payments:plans")).status_code, 200)
        # Reusing the same code is not an error, it is simply already done.
        self.assertRedirects(self.submit(code), reverse("core:dashboard_router"), fetch_redirect_response=False)

    def test_the_code_rotates_when_a_new_email_is_requested(self):
        old_code = self.issue()
        self.assertRedirects(self.submit(old_code), reverse("core:dashboard_router"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)
        # A fresh registration cycle: the address is back under verification.
        User.objects.filter(pk=self.user.pk).update(is_verified=False, verification_sent_at=None)
        self.user.refresh_from_db()
        new_code = self.issue()
        self.assertNotEqual(old_code, new_code)
        self.assertNotIn(old_code, mail.outbox[-1].body)

    def test_spaces_and_dashes_are_accepted_because_only_digits_matter(self):
        code = self.issue()
        self.assertEqual(normalise_code(f" {code[:3]} {code[3:]} "), code)
        self.assertEqual(normalise_code(f"{code[:3]}-{code[3:]}"), code)
        self.assertRedirects(self.submit(f"{code[:2]} {code[2:4]}-{code[4:]}"),
                             reverse("core:dashboard_router"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)

    def test_a_wrong_code_never_verifies_and_runs_out_of_attempts(self):
        code = self.issue()
        wrong = "000000" if code != "000000" else "111111"
        for used in range(1, code_attempts_allowed() + 1):
            self.assertRedirects(self.submit(wrong), reverse("accounts:verification_pending"),
                                 fetch_redirect_response=False)
            self.user.refresh_from_db()
            self.assertFalse(self.user.is_verified)
            left = code_attempts_allowed() - used
            page = self.client.get(reverse("accounts:verification_pending")).content.decode()
            self.assertIn(f"{left} attempt" if left else "Request a new email", page)
        # The budget is gone: even the right code is refused until a resend.
        self.submit(code)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)
        self.assertIn("Too many wrong codes", self.client.get(reverse("accounts:verification_pending")).content.decode())
        # A new email clears the budget and issues a new code.
        new_code = self.issue()
        self.assertRedirects(self.submit(new_code), reverse("core:dashboard_router"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)

    def test_an_expired_code_is_refused(self):
        code = self.issue()
        User.objects.filter(pk=self.user.pk).update(
            verification_sent_at=timezone.now() - timedelta(seconds=code_lifetime() + 1))
        self.assertRedirects(self.submit(code), reverse("accounts:verification_pending"),
                             fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)
        self.assertIn("That code has expired", self.client.get(reverse("accounts:verification_pending")).content.decode())
        # A new email makes the same account verifiable again.
        self.assertRedirects(self.submit(self.issue()), reverse("core:dashboard_router"),
                             fetch_redirect_response=False)

    def test_a_code_only_works_for_its_own_account(self):
        other = User.objects.create_user("othercode", email="other-code@example.test",
                                         password="StrongPassword123!", role="STUDENT")
        other.verification_required = True
        other.is_verified = False
        other.save(update_fields=["verification_required", "is_verified"])
        send_verification(other)
        other.refresh_from_db()
        their_code = verification_code(other)
        self.issue()
        self.submit(their_code)
        self.user.refresh_from_db()
        other.refresh_from_db()
        self.assertFalse(self.user.is_verified)
        self.assertFalse(other.is_verified)

    def test_changing_the_address_invalidates_the_old_code(self):
        code = self.issue()
        User.objects.filter(pk=self.user.pk).update(email="moved@example.test")
        self.user.refresh_from_db()
        self.submit(code)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)

    def test_short_or_empty_codes_are_rejected_without_using_an_attempt(self):
        code = self.issue()
        for value in ("", "12345", "1234567", "abcdef", "12 34"):
            with self.subTest(value=value):
                self.assertRedirects(self.submit(value), reverse("accounts:verification_pending"),
                                     fetch_redirect_response=False)
                self.user.refresh_from_db()
                self.assertFalse(self.user.is_verified)
                page = self.client.get(reverse("accounts:verification_pending")).content.decode()
                self.assertIn("six digits", page)
        # No attempt was spent, so the real code still works.
        self.assertRedirects(self.submit(code), reverse("core:dashboard_router"), fetch_redirect_response=False)

    def test_the_code_endpoint_needs_a_signed_in_account_and_a_post(self):
        code = self.issue()
        self.client.logout()
        anonymous = self.submit(code)
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn(reverse("accounts:login"), anonymous["Location"])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("accounts:verification_code")).status_code, 405)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)

    def test_an_account_that_does_not_need_verification_is_sent_to_its_dashboard(self):
        User.objects.filter(pk=self.user.pk).update(verification_required=False, is_verified=False)
        self.user.refresh_from_db()
        self.assertRedirects(self.submit("123456"), reverse("core:dashboard_router"),
                             fetch_redirect_response=False)
        self.assertRedirects(self.pending_page(), reverse("core:dashboard_router"),
                             fetch_redirect_response=False)

    def test_the_email_never_contains_a_stale_code_or_the_local_origin(self):
        code = self.issue()
        body = mail.outbox[-1].body
        self.assertNotIn("127.0.0.1", body)
        self.assertNotIn("testserver", body)
        self.assertEqual(re.findall(r"\b\d{6}\b", body), [code])
