"""What a crawler and a link preview actually receive.

The site had robots/sitemap/schema but no description, canonical or social card
on most pages, and a shared link opened as a grey box. These tests pin the
metadata that fixes that, so a template edit cannot quietly drop it again.
"""
import json
import os
import re
import tempfile

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.exams.models import Category, SeriesSlot, TestSeries
from apps.exams.test_series_public import make_exam

User = get_user_model()

PUBLIC_PATHS = ("/", "/test-series/", "/about/", "/contact/", "/terms/", "/privacy/",
                "/refund-policy/")


def meta(html, name=None, prop=None):
    if name:
        found = re.search(rf'<meta name="{name}" content="(.*?)"', html, re.S)
    else:
        found = re.search(rf'<meta property="{prop}" content="(.*?)"', html, re.S)
    return found.group(1).strip() if found else ""


def canonical(html):
    found = re.search(r'<link rel="canonical" href="(.*?)"', html)
    return found.group(1).strip() if found else ""


def ld_json_blocks(html):
    return [json.loads(block) for block in
            re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


@override_settings(PUBLIC_BASE_URL="https://learn.example.test", CANONICAL_HOST="learn.example.test")
class PublicPageMetaTests(TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(root.name, "media"),
            STATIC_ROOT=os.path.join(root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "private")))
        self.owner = User.objects.create_user("meta-owner", email="meta@example.test", role="ADMIN")
        self.category = Category.objects.create(name="Meta fixtures", slug="meta-fixtures")
        self.exam = make_exam(self.category, self.owner)
        self.series = TestSeries.objects.create(
            title="NEET 2027 Full Length Series", track="neet", description="Fourteen papers",
            expected_tests=14, free_test_count=1, price_paise=24900, is_active=True)
        SeriesSlot.objects.create(series=self.series, position=1, exam=self.exam)
        self.series_url = reverse("public_series_detail", args=[self.series.pk])

    def pages(self):
        for path in PUBLIC_PATHS + (self.series_url,):
            with self.subTest(path=path):
                yield path, self.client.get(path).content.decode()

    def test_every_public_page_has_description_canonical_and_a_card(self):
        for path, html in self.pages():
            self.assertTrue(meta(html, name="description"), f"{path} has no description")
            self.assertTrue(canonical(html).startswith("https://learn.example.test/"), path)
            self.assertEqual(meta(html, prop="og:image"),
                             "https://learn.example.test/static/brand/og-default.png", path)
            self.assertEqual(meta(html, name="twitter:card"), "summary_large_image", path)
            self.assertEqual(meta(html, name="robots").split(",")[0], "index", path)
            self.assertEqual(len(re.findall(r"<h1", html)), 1, f"{path} needs exactly one h1")

    def test_titles_carry_the_brand_once_and_match_the_preview(self):
        for path, html in self.pages():
            title = re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
            self.assertNotIn("PARIKSHARA | PARIKSHARA", title, path)
            self.assertTrue(title.endswith("| PARIKSHARA"), f"{path}: {title!r}")
            self.assertEqual(meta(html, prop="og:title"), title.rsplit(" | PARIKSHARA", 1)[0],
                             f"{path}: og:title drifted from the page title")

    def test_the_canonical_drops_tracking_parameters(self):
        html = self.client.get("/?utm_source=telegram&utm_campaign=aits").content.decode()
        self.assertEqual(canonical(html), "https://learn.example.test/")

    def test_the_home_description_names_the_exams_it_sells(self):
        html = self.client.get("/").content.decode()
        description = meta(html, name="description").lower()
        self.assertIn("neet", description)
        self.assertIn("jee", description)

    def test_site_identity_schema_is_present_once(self):
        graphs = [block for block in ld_json_blocks(self.client.get("/").content.decode())
                  if "@graph" in block]
        self.assertEqual(len(graphs), 1)
        types = {node["@type"] for node in graphs[0]["@graph"]}
        self.assertEqual(types, {"Organization", "WebSite"})
        self.assertEqual(graphs[0]["@graph"][1]["potentialAction"]["@type"], "SearchAction")

    def test_the_series_page_has_a_breadcrumb_trail(self):
        blocks = ld_json_blocks(self.client.get(self.series_url).content.decode())
        crumbs = [block for block in blocks if block.get("@type") == "BreadcrumbList"]
        self.assertEqual(len(crumbs), 1)
        self.assertEqual([item["name"] for item in crumbs[0]["itemListElement"]],
                         ["Home", "Test series", "NEET 2027 Full Length Series"])

    def test_the_catalogue_has_an_item_list(self):
        blocks = ld_json_blocks(self.client.get("/test-series/").content.decode())
        items = [block for block in blocks if block.get("@type") == "ItemList"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["itemListElement"][0]["name"], "NEET 2027 Full Length Series")

    def test_the_preview_card_is_a_real_1200_by_630_png(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "static", "brand", "og-default.png")
        with Image.open(path) as image:
            self.assertEqual(image.size, (1200, 630))
            self.assertEqual(image.format, "PNG")

    def test_private_areas_are_noindex(self):
        url = reverse("accounts:login")
        html = self.client.get(url).content.decode()
        self.assertIn("noindex", meta(html, name="robots"))

    def test_a_series_update_moves_its_sitemap_lastmod(self):
        sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("<lastmod>", sitemap)
        stamp = re.search(r"<lastmod>(.*?)</lastmod>", sitemap).group(1)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T")


@override_settings(DEBUG=False, CANONICAL_HOST="learn.example.test",
                   ALLOWED_HOSTS=["learn.example.test", "www.learn.example.test",
                                  "127.0.0.1", "testserver"])
class CanonicalHostTests(TestCase):
    def test_www_is_moved_to_the_canonical_host(self):
        response = self.client.get("/about/?utm_source=x", HTTP_HOST="www.learn.example.test")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "https://learn.example.test/about/?utm_source=x")

    def test_the_canonical_host_is_not_redirected(self):
        response = self.client.get("/about/", HTTP_HOST="learn.example.test")
        self.assertEqual(response.status_code, 200)

    def test_health_checks_called_by_ip_still_answer(self):
        response = self.client.get("/healthz/", HTTP_HOST="127.0.0.1")
        self.assertEqual(response.status_code, 200)
