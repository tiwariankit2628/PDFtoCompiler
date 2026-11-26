"""The Razorpay report must be honest, useful and free of secrets."""
from io import StringIO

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
