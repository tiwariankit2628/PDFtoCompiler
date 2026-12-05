"""robots.txt, sitemap.xml and the structured data must describe the real site."""
import json
import os
import tempfile

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.exams.models import Category, SeriesSlot, TestSeries

from apps.exams.test_series_public import make_exam

User = get_user_model()


@override_settings(PUBLIC_BASE_URL="https://learn.example.test")
class SeoTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(self.root.name, "media"),
            STATIC_ROOT=os.path.join(self.root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private"),
        ))
        self.owner = User.objects.create_user("seo-owner", email="seo@example.test", role="ADMIN")
        self.category = Category.objects.create(name="SEO fixtures", slug="seo-fixtures")
        self.exam = make_exam(self.category, self.owner)

        self.live = TestSeries.objects.create(
            title="NEET 2027 Chapter Practice", track="neet", subject="Biology",
            description="Short chapter tests", expected_tests=24, free_test_count=1,
            price_paise=14900, is_active=True)
        SeriesSlot.objects.create(series=self.live, position=1, exam=self.exam)

        # Active but empty: the public detail page 404s, so the sitemap must skip it.
        self.empty = TestSeries.objects.create(
            title="Draft series with no tests", track="neet", expected_tests=5,
            price_paise=29900, is_active=True)

        self.hidden = TestSeries.objects.create(
            title="Hidden series", track="jee", expected_tests=5,
            price_paise=29900, is_active=False)
        # One exam can sit in one slot only, so the hidden series needs its own.
        hidden_exam = make_exam(self.category, self.owner, title="Hidden Mock", target="jee")
        SeriesSlot.objects.create(series=self.hidden, position=1, exam=hidden_exam)

    def test_robots_points_at_the_sitemap_and_closes_private_areas(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain", response["Content-Type"])
        body = response.content.decode()
        self.assertIn("Sitemap: https://learn.example.test/sitemap.xml", body)
        for closed in ("/founder/", "/auth/", "/payments/", "/questions/"):
            self.assertIn(f"Disallow: {closed}", body)
        # The admin path is configurable and meant to be unguessable.
        self.assertNotIn("admin", body.lower().replace("user-agent", ""))

    def test_sitemap_lists_pages_a_stranger_can_open(self):
        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(f"https://learn.example.test{reverse('public_series_detail', args=[self.live.pk])}", body)
        self.assertIn("https://learn.example.test/", body)
        # Nothing that 404s or needs a login.
        self.assertNotIn(reverse("public_series_detail", args=[self.empty.pk]), body)
        self.assertNotIn(reverse("public_series_detail", args=[self.hidden.pk]), body)
        self.assertNotIn("/founder/", body)

    def test_series_page_carries_course_structured_data(self):
        response = self.client.get(reverse("public_series_detail", args=[self.live.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('type="application/ld+json"', body)
        raw = body.split('type="application/ld+json">', 1)[1].split("</script>", 1)[0]
        schema = json.loads(raw)
        self.assertEqual(schema["@type"], "Course")
        self.assertEqual(schema["name"], "NEET 2027 Chapter Practice")
        self.assertEqual(schema["offers"]["price"], "149.00")
        self.assertEqual(schema["offers"]["priceCurrency"], "INR")
        self.assertTrue(schema["isAccessibleForFree"])
        self.assertTrue(schema["url"].startswith("https://learn.example.test/"))

    def test_structured_data_never_escapes_its_script_tag(self):
        self.live.description = "</script><script>alert(1)</script>"
        self.live.save(update_fields=["description"])
        body = self.client.get(reverse("public_series_detail", args=[self.live.pk])).content.decode()
        raw = body.split('type="application/ld+json">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<script", raw)
        self.assertEqual(json.loads(raw)["description"], "</script><script>alert(1)</script>")
