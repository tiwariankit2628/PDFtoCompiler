"""Live-mode rules for the payment gateway.

Test mode must never take real money, live mode must never hand out a sandbox
entitlement, and either mismatch closes checkout instead of guessing.
"""
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.payments import gateway

LIVE_KEY = "rzp_live_Test1234abcd"
TEST_KEY = "rzp_test_Unit123"


class GatewayModeTests(TestCase):
    """Unit-level: what gateway_ready() accepts in each mode."""

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_live_mode_is_ready_with_live_key_and_webhook(self):
        self.assertTrue(gateway.payments_live())
        self.assertTrue(gateway.gateway_ready())
        self.assertTrue(gateway.gateway_ready(require_webhook=True))

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=TEST_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_live_mode_refuses_a_test_key(self):
        self.assertFalse(gateway.gateway_ready())

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=True)
    def test_live_mode_refuses_sandbox_credits(self):
        # A live key with sandbox credits on would hand real students a test
        # entitlement, so the gate stays shut rather than half-open.
        self.assertFalse(gateway.gateway_ready())

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_live_mode_needs_a_webhook_secret_for_the_webhook_gate(self):
        self.assertTrue(gateway.gateway_ready())
        self.assertFalse(gateway.gateway_ready(require_webhook=True))

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="placeholder", ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_live_mode_refuses_a_placeholder_secret(self):
        self.assertFalse(gateway.gateway_ready())

    @override_settings(PAYMENTS_MODE="test", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=True)
    def test_test_mode_still_refuses_a_live_key(self):
        self.assertFalse(gateway.payments_live())
        self.assertFalse(gateway.gateway_ready())

    @override_settings(PAYMENTS_MODE="LIVE ", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value", ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_a_strange_mode_value_is_not_treated_as_live(self):
        # settings normalises the value, so an unknown string must not enable
        # real charges by accident. Here the override bypasses normalisation and
        # the comparison stays exact.
        self.assertFalse(gateway.gateway_ready())

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value", ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_client_message_names_the_mode(self):
        with override_settings(RAZORPAY_KEY_ID="rzp_test_nope"):
            with self.assertRaises(gateway.GatewayUnavailable) as caught:
                gateway.client()
        self.assertIn("not configured", str(caught.exception))


class PlansPageWordingTests(TestCase):
    """A live site must never tell a paying student it is a sandbox."""

    def setUp(self):
        from apps.accounts.models import User
        self.student = User.objects.create_user(
            "billing-student", "billing@example.test", "Str0ng-Pass-9x!",
            role=User.Roles.STUDENT, exam_track="jee", is_verified=True)
        self.client.force_login(self.student)

    @override_settings(PAYMENTS_MODE="test", RAZORPAY_KEY_ID=TEST_KEY,
                       RAZORPAY_KEY_SECRET="test-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=True)
    def test_test_mode_says_test_mode(self):
        response = self.client.get(reverse("payments:plans"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test mode only")

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_live_mode_drops_the_sandbox_wording(self):
        response = self.client.get(reverse("payments:plans"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Test mode only")
        self.assertNotContains(response, "Test-mode billing history")
        self.assertContains(response, "Secure payments")
        self.assertContains(response, reverse("core:refund_policy"))
