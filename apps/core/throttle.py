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


def clear(name, request, ident="", **kwargs):
    cache.delete(_cache_key(name, request, ident))
