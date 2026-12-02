from datetime import datetime
from urllib.parse import quote

from django.conf import settings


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
    }

