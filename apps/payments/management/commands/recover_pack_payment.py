"""Grant pack access from a captured payment when the browser callback was lost.

The payment is re-read from Razorpay and must pass the same order, amount,
currency, capture and refund checks as the browser callback and the webhook.
"""
import re

from django.core.management.base import BaseCommand, CommandError

from apps.payments import gateway, pack_gateway
from apps.payments.gateway import InvalidPayment
from apps.payments.models import CreditGrant, PackCheckout


class Command(BaseCommand):
    help = "Verify a captured Razorpay test payment and grant its pack access exactly once."

    def add_arguments(self, parser):
        parser.add_argument("reference", help="Local pack checkout UUID")
        parser.add_argument("payment_id", help="Razorpay pay_... ID shown in the dashboard")
        parser.add_argument("--dry-run", action="store_true", help="Check only; change nothing")

    def handle(self, *args, **options):
        try:
            checkout = PackCheckout.objects.select_related("user").get(reference=options["reference"])
        except (PackCheckout.DoesNotExist, ValueError):
            raise CommandError("No pack checkout matches that reference.") from None
        payment_id = options["payment_id"].strip()
        if not re.fullmatch(r"pay_[A-Za-z0-9]+", payment_id):
            raise CommandError("That is not a Razorpay payment ID (pay_...).")
        if CreditGrant.objects.filter(checkout=checkout).exists() and checkout.status == PackCheckout.Status.PAID:
            self.stdout.write(self.style.WARNING(
                f"Access already granted for {checkout.reference}; nothing to recover."))
            return
        if not gateway.gateway_ready():
            raise CommandError("The checkout gate is closed. Configure the test keys first.")

        try:
            payment = gateway.client().payment.fetch(payment_id, timeout=15)
        except Exception:
            raise CommandError("Razorpay did not return that payment. Nothing was changed.") from None
        if not isinstance(payment, dict) or payment.get("id") != payment_id:
            raise CommandError("Razorpay returned an unexpected payment record. Nothing was changed.")

        if options["dry_run"]:
            try:
                pack_gateway._validate_capture_snapshot(checkout, payment)  # noqa: SLF001 - read-only check
            except InvalidPayment as error:
                raise CommandError(f"This payment cannot grant access: {error}") from None
            self.stdout.write(self.style.SUCCESS("Payment matches this checkout. Re-run without --dry-run to grant."))
            return

        try:
            pack_gateway.activate_capture(checkout.pk, payment)
        except InvalidPayment as error:
            if CreditGrant.objects.filter(checkout=checkout).exists():
                self.stdout.write(self.style.WARNING(f"Access already granted: {error}"))
                return
            raise CommandError(f"Nothing was granted: {error}") from None

        checkout.refresh_from_db()
        self.stdout.write(self.style.SUCCESS(
            f"Verified {payment_id} for {checkout.reference}: status {checkout.get_status_display()}, "
            f"Rs {checkout.price_rupees}, {checkout.units} unit(s) granted."))
