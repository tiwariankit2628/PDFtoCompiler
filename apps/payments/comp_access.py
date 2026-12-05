"""Complimentary series access: given by a person, never written as money.

A student who cannot pay, or whose payment failed through no fault of their own,
should not have to lose a series. The founder gives one series to one account,
with a reason and an end date, and every grant is auditable. Nothing here creates
a checkout, a payment or a credit grant, so revenue reporting stays honest.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import SeriesAccess
from .services import lock_practice_user

# The picker offers these; any positive number of days is still accepted.
DURATIONS = (("90", "90 days"), ("180", "6 months"), ("365", "1 year"), ("lifetime", "No expiry"))
MAX_DAYS = 3650

def live_q():
    """Rows that still count, evaluated now (never captured at import time)."""
    return Q(revoked_at__isnull=True) & (Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))


class AccessError(Exception):
    """A message that is safe to show the founder."""


def _expiry(duration):
    if duration == "lifetime":
        return None
    try:
        days = int(duration)
    except (TypeError, ValueError):
        raise AccessError("Choose how long the access should last.") from None
    if not 1 <= days <= MAX_DAYS:
        raise AccessError("Access must last between 1 and 3650 days, or have no expiry.")
    return timezone.now() + timedelta(days=days)


def grant(user, series, *, granted_by, reason="support", note="", duration="lifetime"):
    """Give one series to one student. Calling it twice never duplicates a grant."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("complimentary access must be granted inside transaction.atomic()")
    if user is None or series is None:
        raise AccessError("Choose a student and a series.")
    if user.role != "STUDENT":
        raise AccessError("Complimentary series access can only be given to a student account.")
    if not user.is_active:
        raise AccessError("This account is disabled. Enable it before giving access.")
    if reason not in SeriesAccess.Reason.values:
        raise AccessError("Choose a valid reason.")
    expires_at = _expiry(duration)

    lock_practice_user(user)
    already = SeriesAccess.objects.select_for_update().filter(user=user, series=series).filter(live_q()).first()
    if already:
        raise AccessError(f"Account #{user.pk} already has complimentary access to this series.")
    return SeriesAccess.objects.create(
        user=user, series=series, granted_by=granted_by, reason=reason,
        note=(note or "").strip()[:200], expires_at=expires_at)


def revoke(access, *, revoked_by, note=""):
    """Remove the access only. Attempts, results and review pages stay intact."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("complimentary access must be revoked inside transaction.atomic()")
    if access.revoked_at is not None:
        raise AccessError("This access was already revoked.")
    access.revoked_at = timezone.now()
    access.revoked_by = revoked_by
    access.revoke_note = (note or "").strip()[:200]
    access.save(update_fields=["revoked_at", "revoked_by", "revoke_note"])
    return access
