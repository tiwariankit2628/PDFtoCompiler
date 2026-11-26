"""Recovering a captured payment must obey the same rules as the browser callback."""
from io import StringIO

import razorpay
from unittest.mock import MagicMock, patch

from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from .models import CreditGrant, PackCheckout, PackPayment


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
                   ALLOW_TEST_PAYMENT_CREDITS=True,
                   RAZORPAY_KEY_ID="rzp_test_Unit123", RAZORPAY_KEY_SECRET="unit_secret",
                   RAZORPAY_WEBHOOK_SECRET="unit_webhook_secret", DEBUG=True)
class RecoverPackPaymentTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user("recover-user", email="recover@example.test",
                                                role="STUDENT", exam_track="jee")
        self.client.force_login(self.student)
        self.api = razorpay.Client(auth=("rzp_test_Unit123", "unit_secret"))
        self.api.order.create = MagicMock(return_value={
            "id": "order_Recover1", "amount": 9900, "currency": "INR"})
        self.api.payment.fetch = MagicMock()
        patcher = patch("apps.payments.gateway.client", return_value=self.api)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.post(reverse("payments:pack_start", args=["classroom"]), {"accept_terms": "yes"})
        self.checkout = PackCheckout.objects.get(user=self.student)

    def captured(self, **overrides):
        return {"id": "pay_Recover123", "order_id": self.checkout.provider_order_id,
                "status": "captured", "amount": self.checkout.amount_paise,
                "currency": "INR", **overrides}

    def run_command(self, *extra):
        out = StringIO()
        call_command("recover_pack_payment", str(self.checkout.reference), "pay_Recover123",
                     *extra, stdout=out)
        return out.getvalue()

    def test_a_captured_payment_grants_once_and_is_idempotent(self):
        self.api.payment.fetch.return_value = self.captured()
        self.assertIn("Verified pay_Recover123", self.run_command())
        self.checkout.refresh_from_db()
        self.assertEqual(self.checkout.status, PackCheckout.Status.PAID)
        self.assertEqual(CreditGrant.objects.get(checkout=self.checkout).units, 20)
        again = self.run_command()
        self.assertIn("Access already granted", again)
        self.assertEqual(PackPayment.objects.count(), 1)

    def test_the_dry_run_never_writes(self):
        self.api.payment.fetch.return_value = self.captured()
        self.assertIn("Re-run without --dry-run", self.run_command("--dry-run"))
        self.checkout.refresh_from_db()
        self.assertEqual(self.checkout.status, PackCheckout.Status.CREATED)
        self.assertFalse(CreditGrant.objects.exists())

    def test_mismatched_amount_order_or_status_is_refused(self):
        for payment in (self.captured(amount=100), self.captured(order_id="order_Other"),
                        self.captured(status="authorized"),
                        self.captured(amount_refunded=9900, refund_status="full")):
            self.api.payment.fetch.return_value = payment
            with self.assertRaises(CommandError):
                self.run_command()
            self.assertFalse(CreditGrant.objects.exists())
            self.checkout.refresh_from_db()
            self.assertEqual(self.checkout.status, PackCheckout.Status.CREATED)

    def test_a_malformed_payment_id_is_refused_before_any_api_call(self):
        with self.assertRaises(CommandError):
            call_command("recover_pack_payment", str(self.checkout.reference), "order_NotAPayment",
                         stdout=StringIO())
        self.api.payment.fetch.assert_not_called()

    def test_the_list_command_shows_the_next_step(self):
        out = StringIO()
        call_command("pack_checkouts", stdout=out)
        body = out.getvalue()
        self.assertIn(str(self.checkout.reference), body)
        self.assertIn("recover_pack_payment", body)
