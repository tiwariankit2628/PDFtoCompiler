"""The resend button shows the remaining cooldown instead of failing silently."""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import User


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_BASE_URL="https://learn.example.test",
    EMAIL_VERIFICATION_RESEND_SECONDS=60,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ResendCooldownUiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="pendingstudent", email="pending@example.test",
            password="StrongPassword123!", role="STUDENT",
        )
        self.user.verification_required = True
        self.user.is_verified = False
        self.user.save(update_fields=["verification_required", "is_verified"])
        self.assertTrue(self.client.login(username="pendingstudent", password="StrongPassword123!"))

    def test_button_is_disabled_while_the_cooldown_runs(self):
        self.user.verification_sent_at = timezone.now()
        self.user.save(update_fields=["verification_sent_at"])
        body = self.client.get(reverse("accounts:verification_pending")).content.decode()
        self.assertIn("Resend available in", body)
        self.assertIn("data-wait=", body)
        self.assertIn("disabled", body)

    def test_button_is_active_once_the_cooldown_has_passed(self):
        self.user.verification_sent_at = timezone.now() - timedelta(seconds=120)
        self.user.save(update_fields=["verification_sent_at"])
        body = self.client.get(reverse("accounts:verification_pending")).content.decode()
        self.assertIn("Resend verification email", body)
        self.assertIn('data-wait=\"0\"', body)
        self.assertNotIn('data-wait=\"1', body)
