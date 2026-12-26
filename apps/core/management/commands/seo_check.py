"""Answer the only SEO question that matters after a deploy: is it actually live?

`manage.py seo_check` walks the public pages through Django's own test client and
prints what a crawler would receive — status, description, canonical, schema
count — plus which of the three optional env values are set. It never invents a
verification token and never touches the network, so it is safe to run on the
production box.
"""
from __future__ import annotations

import re

from django.conf import settings
from django.core.management.base import BaseCommand
from django.test import Client
from django.urls import NoReverseMatch, reverse

from apps.core.seo import PUBLIC_PAGES, canonical_origin, sitemap_urls

TICK = "\u2713"
CROSS = "\u2717"


def _has(pattern, html):
    return bool(re.search(pattern, html, re.S))


class Command(BaseCommand):
    help = "Check the public SEO surface: metadata, sitemap, robots and the optional env values."

    def add_arguments(self, parser):
        parser.add_argument("--quiet", action="store_true",
                            help="Only print what is wrong.")

    def handle(self, *args, **options):
        quiet = options["quiet"]
        say = (lambda *a, **k: None) if quiet else self.stdout.write

        problems = []
        say(self.style.MIGRATE_HEADING("Environment"))
        for label, value, hint in (
            ("PUBLIC_BASE_URL", getattr(settings, "PUBLIC_BASE_URL", ""), "https://parikshara.in"),
            ("CANONICAL_HOST", getattr(settings, "CANONICAL_HOST", ""), "parikshara.in"),
            ("GOOGLE_SITE_VERIFICATION", getattr(settings, "GOOGLE_SITE_VERIFICATION", ""), "Search Console → HTML tag"),
            ("BING_SITE_VERIFICATION", getattr(settings, "BING_SITE_VERIFICATION", ""), "Bing Webmaster → Meta tag"),
            ("GA4_MEASUREMENT_ID", getattr(settings, "GA4_MEASUREMENT_ID", ""), "G-XXXXXXXXXX"),
        ):
            set_ = bool(str(value).strip())
            say(f"  {TICK if set_ else CROSS} {label}: "
                f"{self.style.SUCCESS(str(value)) if set_ else self.style.WARNING('not set')}"
                f"{'' if set_ else f'  ({hint})'}")
            if not set_ and label in ("PUBLIC_BASE_URL", "CANONICAL_HOST"):
                problems.append(f"{label} is empty — canonical URLs will be wrong.")

        say("")
        say(self.style.MIGRATE_HEADING(f"Canonical origin: {canonical_origin()}"))

        client = Client()
        say("")
        say(self.style.MIGRATE_HEADING("Public pages"))
        for view_name, _change, _priority in PUBLIC_PAGES:
            try:
                path = reverse(view_name)
            except NoReverseMatch:
                problems.append(f"{view_name} does not resolve.")
                continue
            response = client.get(path, follow=True)
            html = response.content.decode(errors="replace")
            ok = response.status_code == 200
            description = _has(r'<meta name="description" content="[^"]+', html)
            canonical = _has(r'<link rel="canonical" href="https?://', html)
            schema = html.count('application/ld+json')
            line = (f"  {TICK if ok else CROSS} {path:<26} {response.status_code}"
                    f"  desc {TICK if description else CROSS}"
                    f"  canonical {TICK if canonical else CROSS}"
                    f"  schema {schema}")
            say(line if ok and description and canonical else self.style.ERROR(line))
            if not ok:
                problems.append(f"{path} returned {response.status_code}.")
            elif not description or not canonical:
                problems.append(f"{path} is missing its description or canonical.")

        say("")
        say(self.style.MIGRATE_HEADING("Crawl files"))
        robots = client.get("/robots.txt")
        sitemap = client.get("/sitemap.xml")
        urls = sitemap_urls(robots.wsgi_request)
        say(f"  {TICK if robots.status_code == 200 else CROSS} /robots.txt ({robots.status_code}) "
            f"{'with Sitemap line' if 'Sitemap:' in robots.content.decode() else 'WITHOUT a Sitemap line'}")
        say(f"  {TICK if sitemap.status_code == 200 else CROSS} /sitemap.xml ({sitemap.status_code}), "
            f"{len(urls)} URLs")
        if robots.status_code != 200 or "Sitemap:" not in robots.content.decode():
            problems.append("robots.txt is missing or has no Sitemap line.")
        if sitemap.status_code != 200:
            problems.append("sitemap.xml is not being served.")
        if not urls:
            problems.append("sitemap.xml is empty — no public series or pages were found.")

        if not quiet:
            say("")
            say(self.style.MIGRATE_HEADING("Next, in the browser"))
            say("  1. https://search.google.com/search-console → Sitemaps → "
                f"{canonical_origin()}/sitemap.xml")
            say("  2. URL Inspection on the home page → Request indexing.")
            say("  3. https://search.google.com/test/rich-results?url="
                f"{canonical_origin()}/neet-test-series/")
            say("  4. Paste a link in a Telegram chat — the preview card should appear.")

        if problems:
            say("")
            say(self.style.ERROR(f"{len(problems)} problem(s):"))
            for problem in problems:
                say(f"  - {problem}")
            raise SystemExit(1)

        say("")
        say(self.style.SUCCESS(f"{TICK} Public SEO surface looks complete."))
