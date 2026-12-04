"""A tiny, dependency-free request throttle for public entry points.

Why this exists: nothing else in the stack slows down a script that guesses
passwords, creates accounts or asks for verification mails in a loop. The
counter lives in Django's cache, so a restart clears it and a multi-process
deployment needs a shared cache (Redis or database cache) to be exact.

Design rules:

* the key never contains a password or a full e-mail address,
* a blocked request gets 429 and no side effect (no mail, no login attempt),
* a successful login clears the counter for that identity,
* limits and windows are settings, so the founder can tune them without code.
"""
from django.conf import settings
from django.core.cache import cache


def _limit(name, default_limit, default_window):
    limit = getattr(settings, name, default_limit)
    window = getattr(settings, f"{name}_WINDOW", default_window)
    try:
        limit = int(limit)
        window = int(window)
    except (TypeError, ValueError):
        return default_limit, default_window
    return max(1, limit), max(1, window)


def client_ip(request):
    """The caller's address, trusting proxy headers only when configured."""
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    return request.META.get("REMOTE_ADDR") or "unknown"


def _cache_key(name, request, ident):
    # Hash the identity so a cache dump does not reveal usernames or IPs.
    import hashlib
    raw = f"{name}|{client_ip(request)}|{ident.lower()[:120]}"
    return "throttle:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def attempts(name, request, ident="", *, limit_name, window_name,
             default_limit, default_window):
    """Current count for this identity (never raises)."""
    limit, _ = _limit(limit_name, default_limit, default_window)
    window = getattr(settings, window_name, default_window)
    key = _cache_key(name, request, ident)
    return int(cache.get(key, 0) or 0), limit, int(window)


def is_blocked(name, request, ident="", **kwargs):
    count, limit, _ = attempts(name, request, ident=ident, **kwargs)
    return count >= limit


def record_failure(name, request, ident="", **kwargs):
    """Count one failed attempt and keep the window sliding from first failure."""
    count, _limit_value, window = attempts(name, request, ident=ident, **kwargs)
    key = _cache_key(name, request, ident)
    cache.set(key, count + 1, timeout=window)
    return count + 1


def backoff_seconds(excess):
    """Exponential wait for the n-th attempt past the limit (never permanent).

    One failure past the limit waits ``THROTTLE_BACKOFF_BASE`` seconds, then
    double that, and so on up to ``THROTTLE_BACKOFF_MAX``. The window still
    expires on its own, so an honest user is never locked out for good -- the
    wait just grows while the guesses keep coming.
    """
    try:
        base = max(1, int(getattr(settings, "THROTTLE_BACKOFF_BASE", 5) or 5))
        cap = max(base, int(getattr(settings, "THROTTLE_BACKOFF_MAX", 900) or 900))
    except (TypeError, ValueError):
        base, cap = 5, 900
    try:
        exponent = max(0, int(excess))
    except (TypeError, ValueError):
        exponent = 0
    # Cap the shift before computing: 2 ** 1000 would hang the worker.
    if exponent > 20:
        return cap
    return min(cap, base * (2 ** exponent))


def retry_after(name, request, ident="", **kwargs):
    """Seconds this caller must wait, or 0 when it is not blocked yet."""
    count, limit, window = attempts(name, request, ident=ident, **kwargs)
    if count < limit:
        return 0
    return min(window, backoff_seconds(count - limit))


def penalise(name, request, ident="", **kwargs):
    """Report the wait for this blocked attempt, then count it.

    Counting the blocked attempt is what makes the next wait longer; without it
    a script that keeps knocking is told the same small number for ever.
    """
    wait = retry_after(name, request, ident=ident, **kwargs)
    record_failure(name, request, ident=ident, **kwargs)
    return wait


def clear(name, request, ident="", **kwargs):
    cache.delete(_cache_key(name, request, ident))
