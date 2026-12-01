"""Response hardening that Django's SecurityMiddleware does not cover.

The policy is deliberately narrow and honest:

* only the platform's own origin may run scripts or post forms,
* Razorpay's hosted checkout is the single allowed third party,
* plug-ins, <base> hijacking and framing are blocked outright,
* ``frame-ancestors`` follows ``X_FRAME_OPTIONS`` so a deliberate local
  iframe preview still works while production stays DENY.

Everything is a response header; nothing here can break a page that already
works in a browser without CSP support, and the whole block can be turned off
with ``SECURITY_CSP_ENABLED=False`` if a future integration needs it.
"""
from django.conf import settings

RAZORPAY = ("https://checkout.razorpay.com", "https://api.razorpay.com",
            "https://lumberjack.razorpay.com")


def content_security_policy():
    """Build the CSP for this deployment, or ``None`` when disabled."""
    if not getattr(settings, "SECURITY_CSP_ENABLED", True):
        return None

    directives = [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' https://checkout.razorpay.com",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https://*.razorpay.com",
        "font-src 'self' data:",
        f"connect-src 'self' {' '.join(RAZORPAY)}",
        f"frame-src 'self' {' '.join(RAZORPAY)}",
        "media-src 'self' blob:",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        # Google Sign-In is a form post to our own view, which redirects to
        # accounts.google.com. Browsers apply form-action to redirect targets
        # too, so without this origin the click is silently blocked and the
        # button appears dead. Only added when the integration is configured,
        # so the policy stays tight on a password-only install.
        "form-action 'self'",
    ]

    if (getattr(settings, "GOOGLE_SIGN_IN_ENABLED", False)
            and getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")):
        directives[-1] = "form-action 'self' https://accounts.google.com"

    frame_options = (getattr(settings, "X_FRAME_OPTIONS", "DENY") or "").upper()
    if frame_options == "DENY":
        directives.append("frame-ancestors 'none'")
    elif frame_options == "SAMEORIGIN":
        directives.append("frame-ancestors 'self'")
    # An empty X_FRAME_OPTIONS means an intentional embed (local preview).

    extra = (getattr(settings, "SECURITY_CSP_EXTRA", "") or "").strip()
    if extra:
        directives.append(extra)
    if not settings.DEBUG:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


class SecurityHeadersMiddleware:
    """Adds CSP, Permissions-Policy and nosniff without overriding Django."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        for header, value in self._headers().items():
            if value and not response.has_header(header):
                response[header] = value
        return response

    @staticmethod
    def _headers():
        policy = content_security_policy()
        headers = {
            # Nothing on the platform needs device APIs; refusing them limits
            # what an injected script could ask the browser for.
            "Permissions-Policy": ("geolocation=(), microphone=(), camera=(), "
                                   "usb=(), midi=(), serial=(), hid=()"),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        }
        if policy:
            headers["Content-Security-Policy"] = policy
        return headers
