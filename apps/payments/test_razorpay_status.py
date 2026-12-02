"""The Razorpay report must be honest, useful and free of secrets."""
from io import StringIO

from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

TEST_KEY = "rzp_test_AbCdEf123456"
TEST_SECRET = "sk_test_super_secret_value"
WEBHOOK_SECRET = "whsec_super_secret_value"


def run():
    out = StringIO()
    call_command("razorpay_status", stdout=out)
    return out.getvalue()


class RazorpayStatusTests(SimpleTestCase):
    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=True,
                       PUBLIC_BASE_URL="https://learn.example.test", DEBUG=False)
    def test_ready_test_configuration_reports_the_webhook_and_hides_secrets(self):
        output = run()
        self.assertIn("key mode          : test", output)
        self.assertIn("checkout gate     : open", output)
        self.assertIn("webhook gate      : open", output)
        self.assertIn("https://learn.example.test/payments/razorpay/webhook/", output)
        self.assertIn("payment.captured", output)
        self.assertNotIn("local-only", output)
        self.assertIn("rzp_test", output)
        self.assertNotIn(TEST_SECRET, output)
        self.assertNotIn(WEBHOOK_SECRET, output)
        self.assertNotIn("Needs attention", output)

    @override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="", RAZORPAY_WEBHOOK_SECRET="",
                       ALLOW_TEST_PAYMENT_CREDITS=False, PUBLIC_BASE_URL="", DEBUG=True)
    def test_empty_configuration_lists_what_is_missing(self):
        output = run()
        self.assertIn("key mode          : unknown", output)
        self.assertIn("checkout gate     : closed", output)
        self.assertIn("RAZORPAY_KEY_ID is missing", output)
        self.assertIn("RAZORPAY_WEBHOOK_SECRET is empty", output)
        self.assertIn("PUBLIC_BASE_URL is empty", output)
        self.assertIn("configure_razorpay.py", output)

    @override_settings(RAZORPAY_KEY_ID="rzp_live_AbCdEf123456", RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=True, DEBUG=False)
    def test_live_keys_are_reported_as_refused(self):
        output = run()
        self.assertIn("key mode          : live", output)
        self.assertIn("Live keys are refused", output)
        self.assertIn("checkout gate     : closed", output)

    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=False, DEBUG=False)
    def test_test_keys_without_the_sandbox_flag_keep_the_gate_closed(self):
        output = run()
        self.assertIn("checkout gate     : closed", output)
        self.assertIn("ALLOW_TEST_PAYMENT_CREDITS is False", output)

    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET="placeholder-value",
                       RAZORPAY_WEBHOOK_SECRET="changeme", ALLOW_TEST_PAYMENT_CREDITS=True)
    def test_placeholder_values_are_called_out(self):
        output = run()
        self.assertIn("RAZORPAY_KEY_SECRET still holds a placeholder value", output)
        self.assertIn("RAZORPAY_WEBHOOK_SECRET still holds a placeholder value", output)
        # the value itself must never be echoed
        self.assertNotIn("placeholder-value", output)
        self.assertNotIn("changeme", output)


class RazorpayLiveStatusTests(SimpleTestCase):
    """In live mode a live key is the expected key, not a problem."""

    @override_settings(RAZORPAY_KEY_ID="rzp_live_AbCdEf123456", RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET, PAYMENTS_MODE="live",
                       ALLOW_TEST_PAYMENT_CREDITS=False, DEBUG=False)
    def test_a_live_configuration_is_reported_as_ready_and_not_as_a_problem(self):
        output = run()
        self.assertIn("key mode          : live", output)
        self.assertIn("mode              : live", output)
        self.assertIn("checkout gate     : open", output)
        self.assertIn("webhook gate      : open", output)
        self.assertNotIn("Needs attention", output)
        self.assertNotIn("Live keys are refused", output)
        self.assertIn("ready for REAL payments", output)
        self.assertNotIn("4111 1111 1111 1111", output)
        self.assertNotIn(TEST_SECRET, output)

    @override_settings(RAZORPAY_KEY_ID="rzp_live_AbCdEf123456", RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET, PAYMENTS_MODE="live",
                       ALLOW_TEST_PAYMENT_CREDITS=True, DEBUG=False)
    def test_live_mode_with_sandbox_credits_switched_on_stays_closed(self):
        output = run()
        self.assertIn("checkout gate     : closed", output)
        self.assertIn("ALLOW_TEST_PAYMENT_CREDITS is True while PAYMENTS_MODE=live", output)
        self.assertIn("Needs attention", output)
        self.assertNotIn("ready for REAL payments", output)


class RazorpayApiCheckTests(SimpleTestCase):
    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=True, DEBUG=False)
    def test_a_good_key_pair_is_reported_without_leaking_anything(self):
        fake = MagicMock()
        fake.order.all.return_value = {"items": [{"id": "order_1"}]}
        with patch("apps.payments.gateway.client", return_value=fake):
            out = StringIO()
            call_command("razorpay_status", check=True, stdout=out)
        body = out.getvalue()
        self.assertIn("API check passed", body)
        self.assertNotIn(TEST_SECRET, body)

    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=True, DEBUG=False)
    def test_a_rejected_key_pair_is_reported_as_a_type_only(self):
        fake = MagicMock()
        fake.order.all.side_effect = RuntimeError(f"bad key {TEST_SECRET}")
        with patch("apps.payments.gateway.client", return_value=fake):
            out = StringIO()
            call_command("razorpay_status", check=True, stdout=out)
        body = out.getvalue()
        self.assertIn("API check failed (RuntimeError)", body)
        self.assertNotIn(TEST_SECRET, body)

    @override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="", ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_the_check_is_skipped_while_the_gate_is_closed(self):
        with patch("apps.payments.gateway.client") as client:
            out = StringIO()
            call_command("razorpay_status", check=True, stdout=out)
        client.assert_not_called()
        self.assertIn("API check skipped", out.getvalue())


class RazorpayStatusLocalOriginTests(SimpleTestCase):
    @override_settings(RAZORPAY_KEY_ID=TEST_KEY, RAZORPAY_KEY_SECRET=TEST_SECRET,
                       RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
                       ALLOW_TEST_PAYMENT_CREDITS=True,
                       PUBLIC_BASE_URL="http://127.0.0.1:8000", DEBUG=True)
    def test_a_local_origin_is_flagged_as_unusable_by_razorpay(self):
        output = run()
        self.assertIn("http://127.0.0.1:8000/payments/razorpay/webhook/", output)
        self.assertIn("local-only", output)
        self.assertIn("Finish the local test first", output)
