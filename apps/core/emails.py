"""Branded transactional email: one HTML wrapper, one plain-text fallback.

Every mail the platform sends already carries a plain-text body, because that
is what shows up in a watch, a terminal client and a spam filter's preview.
This module only adds the HTML alternative on top, so a mail client that can
render it gets the branded version and everything else still works.

The templates use tables and inline CSS on purpose: Gmail, Outlook and Apple
Mail strip stylesheets and flexbox, so the layout has to survive without them.
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string


def public_origin():
    """The origin the mail's links and images must point at.

    A relative /static/... URL is meaningless inside an inbox, so the asset URL
    is built from PUBLIC_BASE_URL. Falling back to the live domain keeps a
    misconfigured environment from shipping a broken logo.
    """
    base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
    parts = urlsplit(base) if base else None
    if parts and parts.scheme in ("http", "https") and parts.hostname:
        return f"{parts.scheme}://{parts.netloc}"
    return "https://parikshara.in"


def brand_context(**extra):
    """Context every branded template needs, without repeating it per call."""
    context = {
        "platform_name": getattr(settings, "PLATFORM_NAME", "PARIKSHARA"),
        "support_email": getattr(settings, "PLATFORM_SUPPORT_EMAIL", ""),
        "site_url": public_origin(),
        "logo_url": f"{public_origin()}/static/brand/parikshara-logo.png",
    }
    context.update(extra)
    return context


def render_html(template_name, **extra):
    return render_to_string(template_name, brand_context(**extra))


def send_branded(subject, text_body, html_template, to_email, *, context=None,
                 from_email=None, fail_silently=False):
    """Send the text body with the branded HTML as an alternative part."""
    message = EmailMultiAlternatives(
        subject,
        text_body,
        from_email or settings.DEFAULT_FROM_EMAIL,
        [to_email],
    )
    message.attach_alternative(render_html(html_template, **(context or {})), "text/html")
    return message.send(fail_silently=fail_silently)
