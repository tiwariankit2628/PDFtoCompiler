"""The answer-first pages, and the promises they make to a crawler.

A catalogue page cannot rank for "neet mock test" — it has no sentence that answers
the question. These pages do, and they are only worth the copy if the FAQ they show
and the FAQPage they claim are the same list, the heading is a real h1, and the
sitemap actually lists them.
"""
import os
import re
import tempfile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.core.test_seo_meta import canonical, ld_json_blocks, meta
from apps.exams.models import Category, SeriesSlot, TestSeries
from apps.exams.test_series_public import make_exam

User = get_user_model()

PAGES = {
    "/neet-test-series/": "NEET test series",
    "/neet-mock-test/": "NEET",
    "/jee-main-mock-test/": "JEE Main",
    "/neet-syllabus/": "NEET syllabus",
}


@override_settings(PUBLIC_BASE_URL="https://learn.example.test", CANONICAL_HOST="learn.example.test")
class ContentPageTests(TestCase):
    def test_each_page_answers_its_own_search(self):
        for path, phrase in PAGES.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                h1 = re.findall(r"<h1[^>]*>(.*?)</h1>", html, re.S)
                self.assertEqual(len(h1), 1, "a page needs exactly one h1")
                self.assertIn(phrase.lower(), re.sub(r"<[^>]+>", "", h1[0]).lower())
                self.assertTrue(meta(html, name="description"))
                self.assertEqual(canonical(html), f"https://learn.example.test{path}")
                title = re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
                self.assertTrue(title.startswith(meta(html, prop="og:title")),
                                "og:title must be the title without the brand suffix")

    def test_the_faq_shown_matches_the_faqpage_schema(self):
        for path in PAGES:
            with self.subTest(path=path):
                html = self.client.get(path).content.decode()
                faq = [block for block in ld_json_blocks(html) if block.get("@type") == "FAQPage"]
                self.assertEqual(len(faq), 1, "one FAQPage per page")
                questions = [item["name"] for item in faq[0]["mainEntity"]]
                self.assertGreaterEqual(len(questions), 4)
                visible = re.sub(r"<[^>]+>", " ", html)
                for question in questions:
                    self.assertIn(question, visible, "schema question is not on the page")

    def test_the_crumb_points_back_home(self):
        for path in PAGES:
            with self.subTest(path=path):
                html = self.client.get(path).content.decode()
                crumbs = [b for b in ld_json_blocks(html) if b.get("@type") == "BreadcrumbList"]
                self.assertEqual(len(crumbs), 1)
                items = crumbs[0]["itemListElement"]
                self.assertEqual(items[0]["position"], 1)
                self.assertEqual(items[-1]["item"], f"https://learn.example.test{path}")

    def test_the_sitemap_lists_them(self):
        body = self.client.get("/sitemap.xml").content.decode()
        for path in PAGES:
            self.assertIn(f"https://learn.example.test{path}", body)

    def test_the_footer_links_to_them_from_the_home_page(self):
        html = self.client.get("/").content.decode()
        for path in PAGES:
            self.assertIn(f'href="{path}"', html)

    def test_the_syllabus_pdf_ships_with_the_homework(self):
        path = os.path.join(settings.BASE_DIR, "static", "guides",
                            "parikshara-aits-neet-syllabus.pdf")
        self.assertTrue(os.path.exists(path), "the syllabus page offers a download that must exist")
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(4), b"%PDF")


@override_settings(PUBLIC_BASE_URL="https://learn.example.test", CANONICAL_HOST="learn.example.test")
class SeriesCardTests(TestCase):
    """A landing page may only advertise a paper that exists."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(root.name, "media"),
            STATIC_ROOT=os.path.join(root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "private")))
        self.owner = User.objects.create_user("card-owner", email="cards@example.test", role="ADMIN")
        category = Category.objects.create(name="Card fixtures", slug="card-fixtures")
        self.exam = make_exam(category, self.owner)

    def series(self, title, track="neet", ready=True):
        series = TestSeries.objects.create(
            title=title, track=track, description="Papers", expected_tests=1,
            free_test_count=1, price_paise=24900, is_active=True)
        if ready:
            SeriesSlot.objects.create(series=series, position=1, exam=self.exam)
        return series

    def test_a_live_series_is_linked_with_its_paper_count(self):
        live = self.series("NEET 2027 AITS")
        html = self.client.get("/neet-mock-test/").content.decode()
        self.assertIn(f'href="/test-series/{live.pk}/"', html)
        self.assertIn("1 full-length paper", html)

    def test_a_series_without_a_ready_paper_is_not_advertised(self):
        self.series("NEET 2028 Draft", ready=False)
        html = self.client.get("/neet-mock-test/").content.decode()
        self.assertNotIn("NEET 2028 Draft", html)
        self.assertIn("being prepared", html)

    def test_the_series_page_lists_the_neet_series_as_a_course_list(self):
        neet = self.series("NEET 2027 AITS")
        # A second exam is needed because one exam can only sit in one slot.
        jee_exam = make_exam(Category.objects.create(name="Card JEE", slug="card-jee"),
                             self.owner, title="JEE Full Mock 01", target="jee")
        jee = TestSeries.objects.create(
            title="JEE 2027 AITS", track="jee", description="Papers", expected_tests=1,
            free_test_count=1, price_paise=24900, is_active=True)
        SeriesSlot.objects.create(series=jee, position=1, exam=jee_exam)
        html = self.client.get("/neet-test-series/").content.decode()
        lists = [b for b in ld_json_blocks(html) if b.get("@type") == "ItemList"]
        self.assertEqual(len(lists), 1)
        self.assertEqual(len(lists[0]["itemListElement"]), 1, "only the NEET series belongs here")
        self.assertTrue(lists[0]["itemListElement"][0]["url"].endswith(f"/test-series/{neet.pk}/"))

    def test_the_neet_page_does_not_borrow_jee_series(self):
        jee = self.series("JEE 2027 AITS", track="jee")
        html = self.client.get("/neet-mock-test/").content.decode()
        self.assertNotIn(f'href="/test-series/{jee.pk}/"', html)


@override_settings(PUBLIC_BASE_URL="https://learn.example.test",
                   CANONICAL_HOST="learn.example.test",
                   GA4_MEASUREMENT_ID="", GA4_CONSENT_REQUIRED=True)
class SeoCheckCommandTests(TestCase):
    """The post-deploy check must pass on a healthy site, and say so."""

    def test_it_passes_on_a_healthy_site(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("seo_check", stdout=out)
        text = out.getvalue()
        self.assertIn("Public SEO surface looks complete", text)
        self.assertIn("/neet-test-series/", text)
