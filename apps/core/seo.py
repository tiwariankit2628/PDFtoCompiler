"""What search engines need: robots.txt, sitemap.xml and structured data.

Nothing here is clever. A crawler asks three questions — may I look, which pages
exist, and what is on this page — and these are the answers in the format it
expects. The one rule that matters: the sitemap may only list pages a stranger
can actually open, because a sitemap full of 404s and login redirects teaches
Google to trust the site less.
"""
import json

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.exams.models import TestSeries
from apps.exams.series import slot_ready

# Public pages that exist for everyone. The founder studio, the dashboards, the
# test-taking screens and every checkout stay out: they need a login, and an
# indexed login wall is a bad first impression in a search result.
PUBLIC_PAGES = (
    ("core:home", "monthly", "0.9"),
    ("public_series", "weekly", "0.9"),
    ("core:about", "monthly", "0.5"),
    ("core:contact", "monthly", "0.4"),
    ("core:terms", "yearly", "0.3"),
    ("core:privacy", "yearly", "0.3"),
    ("core:refund_policy", "yearly", "0.3"),
)
PUBLIC_PAGE_NAMES = tuple(name for name, _freq, _priority in PUBLIC_PAGES)


def origin(request):
    """Absolute origin for links inside robots.txt and JSON-LD."""
    base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
    if base.startswith(("http://", "https://")):
        return base
    return f"{request.scheme}://{request.get_host()}"


def indexable_series():
    """Active series with at least one test a visitor can open right now.

    The public detail view raises 404 for anything else, so listing those in the
    sitemap would be advertising a dead end.
    """
    ready = []
    for series in TestSeries.objects.filter(is_active=True).order_by("track", "pk"):
        slots = series.slots.select_related("series", "exam").filter(exam__isnull=False)
        if any(slot_ready(slot) for slot in slots):
            ready.append(series)
    return ready


def sitemap_urls(request):
    """Every page worth indexing, with absolute URLs from the public origin."""
    base = origin(request)
    rows = [
        {"location": f"{base}{reverse(name)}", "changefreq": changefreq, "priority": priority,
         "lastmod": None}
        for name, changefreq, priority in PUBLIC_PAGES
    ]
    rows += [
        {"location": f"{base}{reverse('public_series_detail', args=[series.pk])}",
         "changefreq": "weekly", "priority": "0.8",
         "lastmod": getattr(series, "updated_at", None)}
        for series in indexable_series()
    ]
    return rows




def robots_txt(request):
    """Allow the catalogue, keep the private areas out of the index.

    The Django admin path is deliberately absent: it is configurable and meant
    to be unguessable, so it is not repeated here.
    """
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /founder/",
        "Disallow: /auth/",
        "Disallow: /payments/",
        "Disallow: /questions/",
        "Disallow: /exams/",
        "Disallow: /library/",
        "Disallow: /healthz/",
        "",
        f"Sitemap: {origin(request)}/sitemap.xml",
        "",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


def series_schema(request, series, *, tests, questions, free_tests):
    """schema.org Course + Offer for one public series page.

    The numbers come from the same rows the page renders, so the structured data
    can never claim a test or a price the page does not show.
    """
    url = f"{origin(request)}{reverse('public_series_detail', args=[series.pk])}"
    track = series.track.upper()
    schema = {
        "@context": "https://schema.org",
        "@type": "Course",
        "name": series.title,
        "description": series.description or (
            f"{tests} full-length {track} mock tests with reviewed answer keys. "
            f"The first test is free."
        ),
        "url": url,
        "inLanguage": "en-IN",
        "provider": {
            "@type": "Organization",
            "name": settings.PLATFORM_NAME,
            "url": f"{origin(request)}{reverse('core:home')}",
        },
        "isAccessibleForFree": bool(free_tests),
    }
    if series.price_paise:
        schema["offers"] = {
            "@type": "Offer",
            "price": f"{series.price_paise / 100:.2f}",
            "priceCurrency": "INR",
            "availability": "https://schema.org/InStock",
            "url": url,
        }
    return json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c")


@require_GET
def sitemap_xml(request):
    return render(request, "sitemap.xml", {"urlset": sitemap_urls(request)},
                  content_type="application/xml")
