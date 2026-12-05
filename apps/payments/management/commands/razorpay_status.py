"""Read-only Razorpay readiness report; never prints a secret.

Answers three questions in one screen: are the keys configured, is the checkout
gate open, and what exactly must be pasted into the Razorpay dashboard.
"""
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import reverse

WEBHOOK_EVENTS = (
    "payment.captured",
    "payment.failed",
    "order.paid",
    "refund.processed",
    "subscription.charged",
    "subscription.cancelled",
    "subscription.completed",
    "subscription.halted",
)


def mask(value):
    value = (value or "").strip()
    if not value:
        return "(empty)"
    if len(value) <= 8:
        return value[:2] + "*" * (len(value) - 2)
    return f"{value[:8]}...{value[-4:]}"


class Command(BaseCommand):
    help = "Show how Razorpay checkout is configured (no secrets printed)."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true",
                            help="Also ask Razorpay whether these keys are accepted (one read-only API call).")

    def handle(self, *args, **options):
        from apps.payments.gateway import gateway_ready
        from apps.payments.packs import PRODUCTS

        out = self.stdout.write
        key_id = (settings.RAZORPAY_KEY_ID or "").strip()
        secret = (settings.RAZORPAY_KEY_SECRET or "").strip()
        webhook_secret = (settings.RAZORPAY_WEBHOOK_SECRET or "").strip()

        mode = "unknown"
        if re.fullmatch(r"rzp_test_[A-Za-z0-9]+", key_id):
            mode = "test"
        elif re.fullmatch(r"rzp_live_[A-Za-z0-9]+", key_id):
            mode = "live"

        out("Razorpay configuration")
        out(f"  key id            : {mask(key_id)}")
        out(f"  key mode          : {mode}")
        out(f"  key secret        : {'set' if secret else 'missing'}")
        out(f"  webhook secret    : {'set' if webhook_secret else 'missing'}")
        out(f"  test credits      : {settings.ALLOW_TEST_PAYMENT_CREDITS}")
        # "mode" in this command already means the key's mode (test/live/unknown);
        # the configured run mode is a separate idea and gets its own name.
        payments_mode = getattr(settings, "PAYMENTS_MODE", "test")
        out(f"  mode              : {payments_mode}"
            f"{'' if payments_mode == 'live' else ' (no real money)'}")
        out(f"  checkout gate     : {'open' if gateway_ready() else 'closed'}")
        out(f"  webhook gate      : {'open' if gateway_ready(require_webhook=True) else 'closed'}")
        out(f"  DEBUG             : {settings.DEBUG}")
        out("")

        if options["check"]:
            self._api_check(out)

        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
        parts = urlsplit(base) if base else None
        if parts and parts.scheme in ("http", "https") and parts.hostname:
            out("Paste this in the Razorpay dashboard -> Settings -> Webhooks")
            out(f"  URL    : {base}{reverse('payments:webhook')}")
            out(f"  secret : the same value as RAZORPAY_WEBHOOK_SECRET")
            out("  events : " + ", ".join(WEBHOOK_EVENTS))
            if parts.scheme != "https" or parts.hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
                out("  note   : this origin is local-only, so Razorpay cannot call it.")
                out("           Finish the local test first; set PUBLIC_BASE_URL to the public")
                out("           HTTPS origin (tunnel or domain) before registering the webhook.")
        else:
            out("PUBLIC_BASE_URL is empty, so no webhook URL can be shown. Set the")
            out("public origin first (docs/deployment.md); Razorpay cannot reach localhost.")
        out("")
        out("Products on sale")
        for product in PRODUCTS.values():
            out(f"  {product.code:<16} Rs {product.price_rupees:>7}  {product.detail}")
        out("")

        problems = []
        # A live key is only a problem while the site still runs in test mode;
        # once PAYMENTS_MODE=live it is the expected key.
        if mode == "live" and payments_mode != "live":
            problems.append(
                "Live keys are refused in test mode on purpose. Use rzp_test_ keys for sandbox "
                "work, or set PAYMENTS_MODE=live (and ALLOW_TEST_PAYMENT_CREDITS=False) to take "
                "real money; see docs/payments-live.md.")
        elif mode == "unknown":
            problems.append("RAZORPAY_KEY_ID is missing or not a Razorpay key (rzp_test_...).")
        if mode == "test" and not settings.ALLOW_TEST_PAYMENT_CREDITS:
            problems.append(
                "ALLOW_TEST_PAYMENT_CREDITS is False, so the gate stays closed and paid packs "
                "cannot be granted. Set it True only on a sandbox database.")
        if payments_mode == "live" and settings.ALLOW_TEST_PAYMENT_CREDITS:
            problems.append(
                "ALLOW_TEST_PAYMENT_CREDITS is True while PAYMENTS_MODE=live, so the checkout "
                "gate stays closed (sandbox credits must never mint real access). "
                "Set it False to take real money; see docs/payments-live.md.")
        if not secret:
            problems.append("RAZORPAY_KEY_SECRET is empty.")
        elif any(x in secret.lower() for x in ("placeholder", "changeme", "example")):
            problems.append("RAZORPAY_KEY_SECRET still holds a placeholder value.")
        if not webhook_secret:
            problems.append("RAZORPAY_WEBHOOK_SECRET is empty; real webhooks will be rejected (503).")
        elif any(x in webhook_secret.lower() for x in ("placeholder", "changeme", "example")):
            problems.append("RAZORPAY_WEBHOOK_SECRET still holds a placeholder value.")
        if settings.DEBUG and mode == "test":
            out("Note: DEBUG is on, which is correct for local test checkout.")

        if problems:
            out("Needs attention")
            for item in problems:
                out(f"  - {item}")
            out("")
            out("Configure in one go:  python tools/configure_razorpay.py")
        elif payments_mode == "live":
            out("Checkout is ready for REAL payments. Nothing is charged until a")
            out("student opens checkout and pays on Razorpay's page.")
            out("Make one small real payment yourself, then refund it from the")
            out("Razorpay dashboard, to prove the webhook unlocks access.")
        else:
            out("Checkout is ready for test payments. Card 4111 1111 1111 1111,")
            out("any future expiry, CVV 123, OTP 1234 (Razorpay test mode).")
            out("Verify one real test payment end to end before any live launch.")

    def _api_check(self, out):
        from apps.payments.gateway import client, gateway_ready

        if not gateway_ready():
            out("API check skipped: the checkout gate is closed, so no call was made.")
            return
        try:
            orders = client().order.all({"count": 1}, timeout=10)
        except Exception as error:  # noqa: BLE001 - report the type only, never the message
            out(f"API check failed ({type(error).__name__}). The key pair was rejected or")
            out("the network blocked the call. Nothing was charged; fix the keys and retry.")
            return
        items = orders.get("items", []) if isinstance(orders, dict) else []
        out(f"API check passed: Razorpay accepted these keys and returned {len(items)} recent order(s).")
