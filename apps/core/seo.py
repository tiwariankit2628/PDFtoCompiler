"""What search engines need: robots.txt, sitemap.xml and structured data.

Nothing here is clever. A crawler asks three questions — may I look, which pages
exist, and what is on this page — and these are the answers in the format it
expects. The one rule that matters: the sitemap may only list pages a stranger
can actually open, because a sitemap full of 404s and login redirects teaches
Google to trust the site less.
"""
import json

from django.conf import settings
from django.http import HttpResponse, HttpResponsePermanentRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.deprecation import MiddlewareMixin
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
    # Answer-first pages for the searches that come before a brand is known.
    ("core:neet_test_series", "weekly", "0.9"),
    ("core:neet_mock_test", "weekly", "0.8"),
    ("core:jee_mock_test", "weekly", "0.8"),
    ("core:neet_syllabus", "monthly", "0.7"),
)
PUBLIC_PAGE_NAMES = tuple(name for name, _freq, _priority in PUBLIC_PAGES)


DEFAULT_DESCRIPTION = (
    "Full-length NEET (UG) and JEE Main mock tests with reviewed answer keys, "
    "real timers and negative marking. The first test of every series is free."
)
DEFAULT_IMAGE_PATH = "brand/og-default.png"


def canonical_origin():
    """The one origin this site is indexed under.

    `PUBLIC_BASE_URL` wins when an installation states its own (the same value
    the verification e-mails are built from), otherwise the canonical host from
    the environment is used. It never comes from the request Host header, so a
    spoofed Host cannot inject itself into a canonical link.
    """
    base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
    if base.startswith(("http://", "https://")):
        return base
    host = (getattr(settings, "CANONICAL_HOST", "") or "parikshara.in").strip().lower()
    return f"https://{host}"


def origin(request):
    """Absolute origin for links inside robots.txt and JSON-LD."""
    return canonical_origin()


def absolute(path):
    if not path.startswith("/"):
        path = "/" + path
    return f"{canonical_origin()}{path}"


def default_og_image():
    from django.templatetags.static import static
    return absolute(static(DEFAULT_IMAGE_PATH))


def _is_ip_address(host):
    parts = host.split(".")
    if len(parts) != 4:
        return ":" in host  # bare IPv6
    return all(part.isdigit() and 0 <= int(part) <= 255 for part in parts)


class CanonicalHostMiddleware(MiddlewareMixin):
    """301 every other hostname to the canonical one.

    Without this, `www.parikshara.in`, the bare IP and the raw hostname are all
    the "same" page to a crawler and split whatever authority the site earns.
    Development hosts, the test client and health checks are left alone.
    """

    def process_request(self, request):
        host = (request.get_host() or "").split(":")[0].lower()
        canonical = (getattr(settings, "CANONICAL_HOST", "") or "").lower()
        if not canonical or not host or host == canonical:
            return None
        # Health checks and uptime monitors call the machine by address; moving
        # them to the public domain would turn a working probe into a redirect.
        if request.path.startswith("/healthz/"):
            return None
        if host in {"localhost", "127.0.0.1", "0.0.0.0", "testserver", "[::1]"}:
            return None
        if getattr(settings, "DEBUG", False):
            return None
        if _is_ip_address(host):
            return None
        if host.endswith(".local"):
            return None
        path = request.get_full_path()
        return HttpResponsePermanentRedirect(f"https://{canonical}{path}")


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


def site_schema():
    """Organization + WebSite, once per page: who this is and its search box.

    Kept apart from the page schema so a search engine can attach the site
    identity to every page without guessing from the layout.
    """
    base = canonical_origin()
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": f"{base}/#organization",
                "name": settings.PLATFORM_NAME,
                "url": base,
                "logo": absolute("/static/brand/parikshara-logo.png"),
                "email": getattr(settings, "PLATFORM_SUPPORT_EMAIL", ""),
                "sameAs": [url for url in
                           (getattr(settings, "SOCIAL_TELEGRAM_URL", "https://t.me/parikshara"),
                            getattr(settings, "SOCIAL_INSTAGRAM_URL", ""),
                            getattr(settings, "SOCIAL_YOUTUBE_URL", "")) if url],
            },
            {
                "@type": "WebSite",
                "@id": f"{base}/#website",
                "url": base,
                "name": settings.PLATFORM_NAME,
                "inLanguage": "en-IN",
                "publisher": {"@id": f"{base}/#organization"},
                "potentialAction": {
                    "@type": "SearchAction",
                    "target": {"@type": "EntryPoint",
                               "urlTemplate": f"{base}/test-series/?q={{search_term_string}}"},
                    "query-input": "required name=search_term_string",
                },
            },
        ],
    }
    return json.dumps(graph, ensure_ascii=False).replace("<", "\\u003c")


def breadcrumb_schema(trail):
    """`trail` is [(name, path)] from the home page down to this page."""
    base = canonical_origin()
    return json.dumps({
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": index, "name": name,
             "item": f"{base}{path}" if path else base}
            for index, (name, path) in enumerate(trail, start=1)
        ],
    }, ensure_ascii=False).replace("<", "\\u003c")


def item_list_schema(series_rows):
    """The catalogue as a list of courses, so the page can win a rich result."""
    base = canonical_origin()
    return json.dumps({
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": [
            {"@type": "ListItem", "position": index,
             "url": f"{base}{reverse('public_series_detail', args=[row['series'].pk])}",
             "name": row["series"].title}
            for index, row in enumerate(series_rows, start=1)
        ],
    }, ensure_ascii=False).replace("<", "\\u003c")


def faq_schema(faq):
    """FAQPage for an answer-first page, built from the same list it renders."""
    return json.dumps({
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": question,
             "acceptedAnswer": {"@type": "Answer", "text": answer}}
            for question, answer in faq
        ],
    }, ensure_ascii=False).replace("<", "\\u003c")
