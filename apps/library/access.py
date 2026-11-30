"""Who may read the library, and which pages are free.

The library is bundled with the paid test series: a student who has paid for
**any** series on their track, or was given complimentary access to one, can
read every page. This is deliberately separate from
``payments.packs.has_series_access``, which unlocks exactly one series and must
never become a track-wide key.
"""
from django.conf import settings
from django.db.models import Q

from apps.core.founder_metrics import CAPTURED
from apps.payments.models import CreditGrant, PackPayment
from apps.payments.packs import active_complimentary_access


def free_page_count():
    """How many pages of every chapter stay readable without any purchase."""
    try:
        return max(0, int(getattr(settings, "LIBRARY_FREE_PAGES", 3)))
    except (TypeError, ValueError):
        return 3


def has_library_access(user):
    """True when the student's track has a paid or granted series of ours."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_staff or user.is_superuser:
        return True  # the founder reviewing the library
    track = getattr(user, "exam_track", "") or ""
    if not track:
        return False
    if active_complimentary_access(user).filter(series__track=track).exists():
        return True
    # A series checkout carries the series itself; the legacy track products
    # (series_jee / series_neet) have no series row and are matched by code.
    series_grant = (Q(checkout__series__track=track)
                    | Q(checkout__series__isnull=True, product=f"series_{track}"))
    grants = CreditGrant.objects.filter(
        series_grant, user=user, checkout__user=user,
        is_revoked=False, remaining__gt=0,
    )
    # A sandbox payment must never become a live entitlement.
    if not settings.ALLOW_TEST_PAYMENT_CREDITS:
        grants = grants.filter(is_test=False)
    if grants.exists():
        return True
    return PackPayment.objects.filter(
        checkout__user=user, checkout__series__track=track, status__in=CAPTURED).exists()


def page_is_free(page):
    return page.sequence <= free_page_count()


def can_read_page(user, page):
    """Free sample pages are readable by anyone signed in; the rest needs access."""
    if page_is_free(page):
        return True
    return has_library_access(user)
