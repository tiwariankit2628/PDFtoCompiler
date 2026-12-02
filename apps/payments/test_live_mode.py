"""Live-mode rules for the payment gateway.

Test mode must never take real money, live mode must never hand out a sandbox
entitlement, and either mismatch closes checkout instead of guessing.
"""
import hashlib
import hmac
import json

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.payments import gateway, pack_gateway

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
        # The pack card itself must stop selling sandbox credits: it used to say
        # "TEST MODE", ask the student to accept "test-mode terms" and offer a
        # "Continue in test mode" button even with live keys installed.
        self.assertNotContains(response, "ONE-TIME · TEST MODE")
        self.assertNotContains(response, "Continue in test mode")
        self.assertNotContains(response, "test-mode terms")
        self.assertContains(response, "Continue to secure payment")


SANDBOX_PHRASES = ("test mode", "test-mode", "no real money", "sandbox")


class TemplateWordingGuardTests(SimpleTestCase):
    """Every sandbox phrase in a student-facing template must be mode-gated.

    A hard-coded "TEST MODE" card shipped once while live keys were installed;
    this keeps that mistake from coming back in any of these templates.
    """

    TEMPLATES = (
        "templates/payments/plans.html",
        "templates/payments/pack_checkout.html",
        "templates/payments/checkout.html",
        "templates/base.html",
        "templates/core/home.html",
        "templates/founder/payments.html",
    )

    def test_sandbox_words_are_inside_a_mode_check(self):
        import pathlib
        from django.conf import settings

        root = pathlib.Path(settings.BASE_DIR)
        offenders = []
        for name in self.TEMPLATES:
            source = (root / name).read_text(encoding="utf-8")
            for number, line in enumerate(source.splitlines(), start=1):
                lowered = line.lower()
                if any(phrase in lowered for phrase in SANDBOX_PHRASES) and "PAYMENTS_LIVE" not in line:
                    offenders.append(f"{name}:{number}")
        self.assertEqual(offenders, [], "sandbox wording leaked outside a PAYMENTS_LIVE branch")


class LiveCaptureGrantTests(TestCase):
    """Real money must create real, usable access - not a sandbox grant.

    The first live payment on the site was captured and then refused with
    "Payment could not be verified", because activation was still hard-wired
    to the sandbox flag and every grant was written with is_test=True. These
    tests pin both halves: the capture must be accepted, and the grant must be
    one the live site treats as paid.
    """

    def setUp(self):
        from apps.accounts.models import User
        from apps.payments.models import PackCheckout

        self.student = User.objects.create_user(
            "live-buyer", "live-buyer@example.test", "Str0ng-Pass-9x!",
            role=User.Roles.STUDENT, exam_track="jee", is_verified=True)
        self.checkout = PackCheckout.objects.create(
            user=self.student, product="classroom", product_name="Classroom student pack",
            amount_paise=9900, units=20, provider_order_id="order_LiveTest0001")

    def payment(self, **overrides):
        data = {"id": "pay_LiveTest0001", "status": "captured", "captured": True,
                "amount": 9900, "currency": "INR", "order_id": "order_LiveTest0001",
                "amount_refunded": 0, "refund_status": None}
        data.update(overrides)
        return data

    def credits(self):
        from apps.payments.packs import balances
        return {row["kind"]: row["paid"] for row in balances(self.student)}

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_a_live_capture_is_accepted_and_grants_usable_credits(self):
        from apps.payments.models import CreditGrant, PackCheckout

        pack_gateway.activate_capture(self.checkout.pk, self.payment())

        grant = CreditGrant.objects.get(checkout=self.checkout)
        self.assertFalse(grant.is_test, "live money must never be stored as a sandbox grant")
        self.assertEqual(grant.remaining, 20)
        self.assertEqual(PackCheckout.objects.get(pk=self.checkout.pk).status,
                         PackCheckout.Status.PAID)
        self.assertEqual(self.credits()["classroom"], 20)

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_an_underpaid_live_capture_is_still_refused(self):
        from apps.payments.gateway import InvalidPayment
        from apps.payments.models import CreditGrant

        with self.assertRaises(InvalidPayment):
            pack_gateway.activate_capture(self.checkout.pk, self.payment(amount=100))
        self.assertFalse(CreditGrant.objects.filter(checkout=self.checkout).exists())

    @override_settings(PAYMENTS_MODE="live", RAZORPAY_KEY_ID=LIVE_KEY,
                       RAZORPAY_KEY_SECRET="live-secret-value",
                       RAZORPAY_WEBHOOK_SECRET="webhook-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_the_signed_capture_webhook_unlocks_a_live_pack(self):
        from apps.payments.models import PackCheckout
        from django.test import Client

        body = json.dumps({"event": "payment.captured",
                           "payload": {"payment": {"entity": self.payment()}}})
        signature = hmac.new(b"webhook-secret-value", body.encode(), hashlib.sha256).hexdigest()
        response = Client().post("/payments/razorpay/webhook/", data=body,
                                 content_type="application/json",
                                 HTTP_X_RAZORPAY_SIGNATURE=signature,
                                 HTTP_X_RAZORPAY_EVENT_ID="event_live_capture_1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PackCheckout.objects.get(pk=self.checkout.pk).status,
                         PackCheckout.Status.PAID)
        self.assertEqual(self.credits()["classroom"], 20)

    @override_settings(PAYMENTS_MODE="test", RAZORPAY_KEY_ID=TEST_KEY,
                       RAZORPAY_KEY_SECRET="test-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=True)
    def test_a_test_capture_still_creates_a_test_grant(self):
        from apps.payments.models import CreditGrant

        pack_gateway.activate_capture(self.checkout.pk, self.payment())
        self.assertTrue(CreditGrant.objects.get(checkout=self.checkout).is_test)

    @override_settings(PAYMENTS_MODE="test", RAZORPAY_KEY_ID=TEST_KEY,
                       RAZORPAY_KEY_SECRET="test-secret-value",
                       ALLOW_TEST_PAYMENT_CREDITS=False)
    def test_test_mode_without_sandbox_credits_still_refuses_to_grant(self):
        from apps.payments.gateway import InvalidPayment
        from apps.payments.models import CreditGrant

        with self.assertRaises(InvalidPayment):
            pack_gateway.activate_capture(self.checkout.pk, self.payment())
        self.assertFalse(CreditGrant.objects.filter(checkout=self.checkout).exists())


class RazorpayBrandingTests(SimpleTestCase):
    """The payer must see the site's name and logo, not the account holder."""

    @override_settings(PUBLIC_BASE_URL="https://parikshara.in")
    def test_the_checkout_logo_is_an_absolute_url_to_a_real_file(self):
        import os

        from django.conf import settings
        from django.test import RequestFactory

        from apps.core.context_processors import platform_context

        data = platform_context(RequestFactory().get("/"))
        self.assertEqual(data["RAZORPAY_CHECKOUT_LOGO"],
                         "https://parikshara.in/static/brand/parikshara-logo.png")
        self.assertTrue(os.path.exists(
            os.path.join(settings.BASE_DIR, "static", "brand", "parikshara-logo.png")))
        self.assertTrue(data["RAZORPAY_THEME_COLOR"].startswith("#"))
        self.assertEqual(data["PLATFORM_NAME"], "PARIKSHARA")

    @override_settings(PUBLIC_BASE_URL="")
    def test_without_a_public_base_url_no_logo_option_is_sent(self):
        from django.test import RequestFactory

        from apps.core.context_processors import platform_context

        self.assertEqual(platform_context(RequestFactory().get("/"))["RAZORPAY_CHECKOUT_LOGO"], "")

    def test_both_checkout_pages_hand_the_brand_to_razorpay(self):
        import os

        from django.conf import settings

        for name in ("templates/payments/pack_checkout.html", "templates/payments/checkout.html"):
            source = open(os.path.join(settings.BASE_DIR, name), encoding="utf-8").read()
            self.assertIn("RAZORPAY_CHECKOUT_LOGO", source, name)
            self.assertIn("image:", source, name)
            self.assertIn("PLATFORM_NAME", source, name)
            self.assertNotIn("name:'Practice plan'", source, name)
