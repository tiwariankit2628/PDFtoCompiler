"""List recent pack checkouts and where each one stopped."""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.payments.models import PackCheckout


class Command(BaseCommand):
    help = "List the latest pack checkouts with their local status and provider order ID."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=10)
        parser.add_argument("--reference", help="Show one checkout only")

    def handle(self, *args, **options):
        queryset = PackCheckout.objects.select_related("user", "series").order_by("-created_at")
        if options["reference"]:
            queryset = queryset.filter(reference=options["reference"])
        limit = max(1, min(options["limit"], 100))
        rows = list(queryset[:limit])
        if not rows:
            self.stdout.write("No pack checkouts recorded yet.")
            return
        self.stdout.write(f"Latest {len(rows)} pack checkout(s)")
        for row in rows:
            granted = row.payments.exclude(status="failed").exists()
            self.stdout.write("")
            self.stdout.write(f"  reference   : {row.reference}")
            self.stdout.write(f"  product     : {row.product_name or row.product}")
            self.stdout.write(f"  amount      : Rs {row.price_rupees}")
            self.stdout.write(f"  status      : {row.get_status_display()}")
            self.stdout.write(f"  order       : {row.provider_order_id or '(not created)'}")
            self.stdout.write(f"  payment row : {'yes' if granted else 'no'}")
            self.stdout.write(f"  created     : {timezone.localtime(row.created_at):%d %b %Y, %H:%M}")
            if row.status == PackCheckout.Status.CREATED and row.provider_order_id:
                self.stdout.write("  next step   : if Razorpay shows a captured payment for this order,")
                self.stdout.write("                run  python manage.py recover_pack_payment "
                                  f"{row.reference} pay_XXXX")
        self.stdout.write("")
        self.stdout.write("A checkout that stays 'Created' means the browser never confirmed the")
        self.stdout.write("capture. Nothing is granted until the server verifies it with Razorpay.")
