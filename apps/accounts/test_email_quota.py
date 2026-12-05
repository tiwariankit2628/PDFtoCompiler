"""A local budget stops the app from exhausting the provider's daily quota."""
from django.core.cache import cache
from django.test import TestCase, override_settings

from .models import User
from .verification import daily_quota_remaining, send_verification


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_BASE_URL="https://learn.example.test",
    DEFAULT_FROM_EMAIL="sender@example.test",
    EMAIL_VERIFICATION_RESEND_SECONDS=0,
    EMAIL_DAILY_LIMIT=2,
)
class EmailQuotaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="quotastudent", email="quota@example.test",
            password="StrongPassword123!", role="STUDENT",
        )

    def tearDown(self):
        cache.clear()

    def test_allows_the_configured_number_then_stops(self):
        self.assertEqual(daily_quota_remaining(), 2)
        self.assertEqual(send_verification(self.user), "sent")
        self.assertEqual(send_verification(self.user), "sent")
        self.assertEqual(daily_quota_remaining(), 0)
        self.assertEqual(send_verification(self.user), "quota")

    def test_a_zero_limit_disables_the_budget(self):
        with override_settings(EMAIL_DAILY_LIMIT=0):
            cache.clear()
            self.assertIsNone(daily_quota_remaining())
            for _ in range(3):
                self.assertEqual(send_verification(self.user), "sent")
