"""Account-bound checkout for fixed, one-time TEST-mode products."""
import json
import logging
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import OperationalError, connection, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import patch_cache_control
from django.views import View

from apps.accounts.models import User
from apps.core.permissions import ActiveUserRequiredMixin
from apps.core.utils import log_audit
from . import gateway, pack_gateway
from .models import PackCheckout
from .packs import PRODUCTS, Product, eligible_products, has_series_access
from .services import lock_practice_user

logger = logging.getLogger(__name__)


class PackMixin(ActiveUserRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        try:
            response = super().dispatch(request, *args, **kwargs)
        except User.DoesNotExist:
            raise Http404() from None
        except OperationalError as exc:
            if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                raise
            response = HttpResponse("Billing is busy. Please retry; no new payment is assumed.", status=503)
            response["Retry-After"] = "1"
        patch_cache_control(response, private=True, no_store=True)
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class StartPackCheckout(PackMixin, View):
    def post(self, request, product_code):
        product = PRODUCTS.get(product_code)
        if not product or product not in eligible_products(request.user):
            raise Http404()
        if request.POST.get("accept_terms") != "yes":
            messages.error(request, "Confirm the product and price before continuing.")
            return redirect("payments:plans")
        if product.code.startswith("series_"):
            # Old URLs remain safe links, but never create a new checkout at a
            # stale hard-coded price. Existing pending orders remain resumable.
            from apps.exams.models import TestSeries
            original = TestSeries.objects.filter(legacy_product=product.code, track=request.user.exam_track).first()
            if not original:
                raise Http404()
            messages.info(request, "Review the current price on this series page before continuing.")
            return redirect("exams:series_detail", pk=original.pk)
        if not gateway.gateway_ready():
            messages.error(request, "Test checkout is not configured. No payment or credits were created.")
            return redirect("payments:plans")
        with transaction.atomic():
            user = lock_practice_user(request.user)
            if not user.is_active or product not in eligible_products(user):
                raise PermissionDenied()
            if user.needs_email_verification:
                return redirect("accounts:verification_pending")
            pending = PackCheckout.objects.filter(user=user, product=product.code, status=PackCheckout.Status.INITIATING).first()
            if pending:
                messages.warning(request, "A previous order needs reconciliation. Contact support before trying again.")
                return redirect("payments:plans")
            existing = PackCheckout.objects.filter(user=user, product=product.code, status=PackCheckout.Status.CREATED).first()
            if existing:
                return redirect("payments:pack_checkout", reference=existing.reference)
            checkout = PackCheckout.objects.create(user=user, product=product.code, amount_paise=product.amount_paise,
                                                   units=product.units, currency="INR")
        log_audit(user, "PACK_TEST_CHECKOUT_STARTED", f"Test checkout {checkout.reference} initiated.", request=request)
        try:
            pack_gateway.create_provider_order(checkout)
        except Exception:
            # Provider may have created an order despite a timeout; leave the
            # initiating record for operator reconciliation, never assume success.
            logger.warning("Could not link test order for checkout %s.", checkout.reference)
            messages.error(request, "Checkout could not be confirmed. No credits were activated; contact support before retrying.")
            return redirect("payments:plans")
        return redirect("payments:pack_checkout", reference=checkout.reference)


class StartSeriesCheckout(PackMixin, View):
    """One test-mode order for the selected series and displayed price."""
    def post(self, request, pk):
        from apps.exams.models import TestSeries
        from apps.exams.series import series_on_sale

        series = get_object_or_404(TestSeries, pk=pk, track=request.user.exam_track, is_active=True)
        destination = lambda: redirect("exams:series_detail", pk=series.pk)
        if not request.user.is_student:
            raise Http404()
        if request.POST.get("accept_terms") != "yes":
            messages.error(request, "Confirm this series and its price before continuing.")
            return destination()
        if not gateway.gateway_ready():
            messages.error(request, "Test checkout is not configured. No payment or access was created.")
            return destination()
        expected = request.POST.get("expected_price_paise", "")
        if not expected.isascii() or not expected.isdecimal() or len(expected) > 10:
            messages.error(request, "Refresh the page and confirm the current price.")
            return destination()
        with transaction.atomic():
            user = lock_practice_user(request.user)
            if not user.is_active or not user.is_student or user.exam_track != series.track:
                raise PermissionDenied()
            if user.needs_email_verification:
                return redirect("accounts:verification_pending")
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk, track=user.exam_track, is_active=True)
            if int(expected) != series.price_paise:
                messages.warning(request, "The price changed. Review the current price before continuing.")
                return destination()
            if not series_on_sale(series):
                messages.warning(request, "This series is not yet available for purchase.")
                return destination()
            if has_series_access(user, series):
                messages.info(request, "You already have access to this series.")
                return destination()
            matching = Q(series=series)
            if series.legacy_product:
                matching |= Q(series__isnull=True, product=series.legacy_product)
            pending = PackCheckout.objects.filter(matching, user=user, status=PackCheckout.Status.INITIATING).first()
            if pending:
                messages.warning(request, "A previous order needs reconciliation. Contact support before trying again.")
                return destination()
            existing = PackCheckout.objects.filter(matching, user=user, status=PackCheckout.Status.CREATED).first()
            if existing:
                if existing.amount_paise != series.price_paise:
                    messages.warning(request, f"An earlier pending checkout retains its original price of ₹{existing.price_rupees}. Review it in billing history or contact support before placing another order.")
                    return destination()
                return redirect("payments:pack_checkout", reference=existing.reference)
            checkout = PackCheckout.objects.create(user=user, product="series", series=series,
                product_name=series.title, amount_paise=series.price_paise, units=1, currency="INR")
        log_audit(user, "PACK_TEST_CHECKOUT_STARTED", f"Test checkout {checkout.reference} initiated.", request=request)
        try:
            pack_gateway.create_provider_order(checkout)
        except Exception:
            logger.warning("Could not link test order for checkout %s.", checkout.reference)
            messages.error(request, "Checkout could not be confirmed. No access was activated; contact support before retrying.")
            return destination()
        return redirect("payments:pack_checkout", reference=checkout.reference)


class PackCheckoutView(PackMixin, View):
    def get(self, request, reference):
        checkout = get_object_or_404(PackCheckout, reference=reference, user=request.user)
        if checkout.status not in (PackCheckout.Status.CREATED, PackCheckout.Status.PAID):
            messages.warning(request, "This checkout is not available.")
            return redirect("payments:plans")
        product = PRODUCTS.get(checkout.product)
        if checkout.series_id and (checkout.product == "series" or checkout.product.startswith("series_")):
            product = Product(checkout.product, checkout.product_name or checkout.series.title, checkout.amount_paise, 1,
                              "STUDENT", "Access to this series and its future published tests")
        return render(request, "payments/pack_checkout.html", {"checkout": checkout,
            "product": product, "public_key": settings.RAZORPAY_KEY_ID if gateway.gateway_ready() else ""})


class VerifyPackCheckout(PackMixin, View):
    def post(self, request, reference):
        checkout = get_object_or_404(PackCheckout, reference=reference, user=request.user)
        try:
            data = json.loads(request.body)
            if not isinstance(data, dict):
                raise ValueError()
            pid, oid, signature = (data.get("razorpay_payment_id", ""), data.get("razorpay_order_id", ""), data.get("razorpay_signature", ""))
            if not all(isinstance(v, str) for v in (pid, oid, signature)):
                raise ValueError()
            pack_gateway.verify_checkout(checkout, pid, oid, signature, request=request)
        except Exception:
            log_audit(request.user, "PACK_PAYMENT_VERIFY_REJECTED", f"Unverified confirmation for {checkout.reference}.", request=request)
            return JsonResponse({"status": "pending", "message": "Payment could not be verified as active and captured. Check billing history or contact support."}, status=400)
        return JsonResponse({"status": "verified", "message": "Test payment verified on the server."})
