"""Synthetic sandbox grants for application tests, never real provider payments."""
from .models import CreditGrant, PackCheckout
from .packs import PRODUCTS


def sandbox_grant(user, product_code, *, remaining=None):
    product = PRODUCTS[product_code]
    series = None
    if product_code in ("series_jee", "series_neet"):
        from apps.exams.models import TestSeries
        series, _ = TestSeries.objects.get_or_create(
            legacy_product=product_code,
            defaults={"track": product_code.removeprefix("series_"), "title": f"{product_code.removeprefix('series_').upper()} series"},
        )
    checkout = PackCheckout.objects.create(
        user=user, product=product_code, series=series, amount_paise=product.amount_paise,
        units=product.units, currency="INR", status=PackCheckout.Status.PAID,
    )
    return CreditGrant.objects.create(
        checkout=checkout, user=user, product=product_code, units=product.units,
        remaining=product.units if remaining is None else remaining, is_test=True,
    )
