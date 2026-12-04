from datetime import datetime
from urllib.parse import quote

from django.conf import settings
from django.templatetags.static import static


def _absolute_static(path):
    """A full https:// URL, because Razorpay fetches the logo itself."""
    base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").rstrip("/")
    return base + static(path) if base else ""


def platform_context(request):
    """
    Exposes platform brand configuration and utility context
    to all rendered templates.
    """
    support_email = getattr(
        settings, "PLATFORM_SUPPORT_EMAIL", "pariksharasupport@gmail.com"
    )
    return {
        "PLATFORM_NAME": getattr(settings, "PLATFORM_NAME", "PARIKSHARA"),
        "PLATFORM_TAGLINE": getattr(
            settings,
            "PLATFORM_TAGLINE",
            "Commercial-Grade Online Examination & Assessment Engine",
        ),
        "PLATFORM_SUPPORT_EMAIL": support_email,
        # Most students read mail in Gmail, not a desktop client, so every
        # "write to us" button opens the Gmail composer directly.
        "PLATFORM_SUPPORT_GMAIL": (
            "https://mail.google.com/mail/?view=cm&fs=1&to="
            + quote(support_email)
        ),
        "PLATFORM_SUPPORT_MAILTO": "mailto:" + support_email,
        "CURRENT_YEAR": datetime.now().year,
        # Legal facts for the terms / privacy / refund pages, so a proprietor
        # can correct an address or GSTIN in .env instead of editing templates.
        "POLICY": {
            "entity": getattr(settings, "POLICY_ENTITY_NAME", "Parikshara"),
            "owner": getattr(settings, "POLICY_OWNER_NAME", "Ankit Tiwari"),
            "address": getattr(settings, "POLICY_ADDRESS", "Bihar, India"),
            "jurisdiction": getattr(settings, "POLICY_JURISDICTION", "Patna, Bihar"),
            "phone": getattr(settings, "POLICY_PHONE", ""),
            "gstin": getattr(settings, "POLICY_GSTIN", ""),
            "effective_date": getattr(settings, "POLICY_EFFECTIVE_DATE", ""),
            "refund_days": getattr(settings, "POLICY_REFUND_WINDOW_DAYS", 7),
            "email": support_email,
        },
        # Reversing "admin:index" raises NoReverseMatch when the admin urls are
        # switched off in production, which used to turn every page into a 500
        # for a signed-in staff member. Expose the path only when they exist.
        # Real money or sandbox? Templates change their wording, never the logic
        # (the gateway decides that), so a live site never says "test mode".
        "PAYMENTS_LIVE": getattr(settings, "PAYMENTS_MODE", "test") == "live",
        # Razorpay's checkout window shows whatever brand we hand it. Without a
        # logo and a name the payer only sees the account holder's legal name,
        # so the shop looks like a person rather than the site they bought from.
        "RAZORPAY_CHECKOUT_LOGO": _absolute_static("brand/parikshara-logo.png"),
        "RAZORPAY_THEME_COLOR": getattr(settings, "RAZORPAY_THEME_COLOR", "#101528"),
        "DJANGO_ADMIN_HREF": (
            "/" + settings.DJANGO_ADMIN_PATH.strip("/") + "/"
            if getattr(settings, "ENABLE_DJANGO_ADMIN", False) else ""
        ),
    }

