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



# ---------------------------------------------------------------------------
# Search engine metadata
# ---------------------------------------------------------------------------
# One phrase per public page, used for <meta name="description"> and for the
# social preview. Titles stay in the templates (the page owns its headline);
# these descriptions live here so a missing block never ships an empty tag.
SEO_DESCRIPTIONS = {
    "core:home": (
        "Full-length NEET (UG) and JEE Main mock tests with reviewed answer keys, "
        "a real timer and negative marking. The first test of every series is free."
    ),
    "public_series": (
        "Every Parikshara test series: how many full-length papers, which subjects "
        "each one covers, the price, and the free first test."
    ),
    "core:about": (
        "Who builds the Parikshara papers, how every question is reviewed by hand, "
        "and why a wrong question is corrected instead of hidden."
    ),
    "core:contact": (
        "Questions about a test series, a payment or a result? Write to "
        "pariksharasupport@gmail.com and we reply within a working day."
    ),
    "core:terms": (
        "The terms you accept when you create a Parikshara account or buy a test "
        "series: access, attempts, conduct and what is not allowed."
    ),
    "core:privacy": (
        "What Parikshara stores about a student, why it is stored, how long it is "
        "kept, and how to ask for a copy or deletion."
    ),
    "core:neet_test_series": (
        "NEET test series with full-length papers on the NTA pattern, reviewed answer "
        "keys, 30% revision in every paper, and the first paper free."
    ),
    "core:neet_mock_test": (
        "Free full-length NEET mock test: 180 questions, 180 minutes, +4/−1 marking, "
        "reviewed answer keys and a free first paper."
    ),
    "core:jee_mock_test": (
        "Free JEE Main mock test on the current 75-question NTA pattern: 25 Physics, "
        "25 Chemistry, 25 Maths in 180 minutes, with reviewed keys."
    ),
    "core:neet_syllabus": (
        "How a 14-paper NEET series covers the NTA syllabus: nine part tests build it, "
        "five full tests run it, and 30% of every paper revisits earlier chapters."
    ),
    "core:refund_policy": (
        "When a Parikshara test-series payment can be refunded, the window, the "
        "process and the timelines."
    ),
}

# Anything behind a login is kept out of the index even when a crawler ignores
# robots.txt; the header is the second lock, not the only one.
NOINDEX_PREFIXES = ("/founder/", "/auth/", "/payments/", "/exams/", "/questions/",
                    "/library/", "/accounts/", "/healthz/", "/media/", "/private/",
                    "/dashboard/", "/admin/")


def seo_context(request):
    from apps.core import seo as seo_module

    view_name = getattr(getattr(request, "resolver_match", None), "view_name", "") or ""
    path = request.path or "/"
    canonical = seo_module.absolute(path)
    description = SEO_DESCRIPTIONS.get(view_name, seo_module.DEFAULT_DESCRIPTION)
    noindex = any(path.startswith(prefix) for prefix in NOINDEX_PREFIXES)
    return {
        "SITE_ORIGIN": seo_module.canonical_origin(),
        "SEO_CANONICAL": canonical,
        "SEO_DESCRIPTION": description,
        "SEO_IMAGE": seo_module.default_og_image(),
        "SEO_IMAGE_WIDTH": 1200,
        "SEO_IMAGE_HEIGHT": 630,
        "SEO_ROBOTS": "noindex, nofollow" if noindex else "index, follow, max-image-preview:large",
        "SEO_INDEXABLE": not noindex,
        # Site identity on every public page; skipped behind a login where it
        # would only add bytes to a page nobody should index.
        "SEO_SITE_SCHEMA": "" if noindex else seo_module.site_schema(),
        "GOOGLE_SITE_VERIFICATION": getattr(settings, "GOOGLE_SITE_VERIFICATION", ""),
        "BING_SITE_VERIFICATION": getattr(settings, "BING_SITE_VERIFICATION", ""),
        "GA4_MEASUREMENT_ID": getattr(settings, "GA4_MEASUREMENT_ID", ""),
        "GA4_CONSENT_REQUIRED": getattr(settings, "GA4_CONSENT_REQUIRED", True),
    }
