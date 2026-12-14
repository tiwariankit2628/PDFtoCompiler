"""One syllabus PDF per series: attached by the founder, readable by students.

The promise being tested: nobody pays for a series without being able to read its
syllabus first, and the file is never reachable by a student of another track or
without a login.
"""
import os
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from pypdf import PdfWriter

from apps.accounts.models import User
from apps.core.models import AuditLog
from apps.exams.models import TestSeries
from apps.exams.syllabus import validate_syllabus_pdf

from .test_admin_series import PASSWORD, StudioTestCase


def pdf_bytes(pages=2):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def syllabus_upload(pages=2, name="aits-syllabus.pdf"):
    return SimpleUploadedFile(name, pdf_bytes(pages), content_type="application/pdf")


@override_settings(DEBUG=True)
class SyllabusValidationTests(TestCase):
    def test_a_pdf_with_pages_is_accepted(self):
        meta = validate_syllabus_pdf(syllabus_upload(pages=3))
        self.assertEqual(meta["pages"], 3)
        self.assertGreater(meta["bytes"], 0)

    def test_a_non_pdf_is_rejected(self):
        from django.core.exceptions import ValidationError
        with self.assertRaisesMessage(ValidationError, "must be a PDF"):
            validate_syllabus_pdf(SimpleUploadedFile("syllabus.txt", b"hello", content_type="text/plain"))

    def test_an_oversized_document_is_rejected(self):
        from django.core.exceptions import ValidationError
        with self.assertRaisesMessage(ValidationError, "pages"):
            validate_syllabus_pdf(syllabus_upload(pages=95))


class FounderSyllabusTests(StudioTestCase):
    def test_the_create_page_asks_for_the_syllabus(self):
        page = self.unlocked().get(reverse("founder:admin_series_create"))
        self.assertContains(page, 'enctype="multipart/form-data"')
        self.assertContains(page, 'name="syllabus_pdf"')
        self.assertContains(page, "Syllabus PDF (one per series)")

    def test_create_a_series_with_a_syllabus_pdf(self):
        client = self.unlocked()
        response = client.post(reverse("founder:admin_series_create"), {
            "title": "AITS 2027", "track": "jee", "subject": "Physics", "description": "",
            "expected_tests": "14", "free_test_count": "1", "price": "249.00",
            "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
            "syllabus_pdf": syllabus_upload(pages=3),
        })
        self.assertEqual(response.status_code, 302)
        series = TestSeries.objects.get(title="AITS 2027")
        self.assertTrue(series.has_syllabus)
        self.assertEqual(series.syllabus_pages, 3)
        self.assertGreater(series.syllabus_bytes, 0)
        self.assertTrue(series.syllabus_file_name.endswith("-syllabus.pdf"))
        self.assertTrue(os.path.exists(series.syllabus_pdf.path))
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_CREATED", user=self.founder).exists())

    def test_a_non_pdf_upload_creates_no_series(self):
        client = self.unlocked()
        response = client.post(reverse("founder:admin_series_create"), {
            "title": "Broken series", "track": "jee", "expected_tests": "4", "free_test_count": "1",
            "price": "0", "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
            "syllabus_pdf": SimpleUploadedFile("notes.txt", b"not a pdf", content_type="text/plain"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "must be a PDF")
        self.assertFalse(TestSeries.objects.filter(title="Broken series").exists())

    def test_the_studio_card_replaces_and_removes_the_pdf(self):
        series = self.make_series(tests=2)
        client = self.unlocked()
        detail = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertContains(detail, "No syllabus attached yet.")

        client.post(reverse("founder:admin_series_syllabus", args=[series.pk]),
                    {"action": "upload", "syllabus_pdf": syllabus_upload(pages=2)})
        series.refresh_from_db()
        self.assertEqual(series.syllabus_pages, 2)
        first_path = series.syllabus_pdf.path
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_SYLLABUS_ATTACHED").exists())

        client.post(reverse("founder:admin_series_syllabus", args=[series.pk]),
                    {"action": "upload", "syllabus_pdf": syllabus_upload(pages=5)})
        series.refresh_from_db()
        self.assertEqual(series.syllabus_pages, 5)
        self.assertFalse(os.path.exists(first_path), "the replaced file should be gone")

        detail = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertContains(detail, "Replace syllabus")

        client.post(reverse("founder:admin_series_syllabus", args=[series.pk]), {"action": "remove"})
        series.refresh_from_db()
        self.assertFalse(series.has_syllabus)
        self.assertEqual(series.syllabus_pages, 0)

    def test_the_command_attaches_a_file_and_lists_it(self):
        series = self.make_series(tests=2)
        handle = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        handle.write(pdf_bytes(4))
        handle.close()
        call_command("attach_series_syllabus", "--series", series.pk, "--file", handle.name, stdout=open(os.devnull, "w"))
        series.refresh_from_db()
        self.assertEqual(series.syllabus_pages, 4)


class StudentSyllabusTests(StudioTestCase):
    def setUp(self):
        super().setUp()
        self.neet_series = TestSeries.objects.create(
            title="AITS NEET 2027", track="neet", expected_tests=14, free_test_count=1,
            price_paise=24900, release_mode=TestSeries.ReleaseMode.INCREMENTAL, is_active=True)
        self.neet_student = User.objects.create_user(
            "aits-student", "aits-student@example.test", PASSWORD,
            role=User.Roles.STUDENT, exam_track="neet")
        self.unlocked().post(reverse("founder:admin_series_syllabus", args=[self.neet_series.pk]),
                             {"action": "upload", "syllabus_pdf": syllabus_upload(pages=3)})
        self.neet_series.refresh_from_db()

    def neet_client(self):
        client = Client()
        client.force_login(self.neet_student)
        return client

    def test_the_series_page_offers_read_and_download(self):
        page = self.neet_client().get(reverse("exams:series_detail", args=[self.neet_series.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Syllabus — read this before you start")
        self.assertContains(page, "Download syllabus")
        self.assertContains(page, reverse("exams:series_syllabus", args=[self.neet_series.pk]))

    def test_a_series_without_a_syllabus_shows_no_card(self):
        bare = TestSeries.objects.create(title="No syllabus series", track="neet",
                                         expected_tests=2, free_test_count=1, is_active=True)
        page = self.neet_client().get(reverse("exams:series_detail", args=[bare.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Download syllabus")

    def test_the_pdf_opens_inline_and_downloads_as_a_file(self):
        client = self.neet_client()
        inline = client.get(reverse("exams:series_syllabus", args=[self.neet_series.pk]))
        self.assertEqual(inline.status_code, 200)
        self.assertEqual(inline["Content-Type"], "application/pdf")
        self.assertIn("inline", inline["Content-Disposition"])

        download = client.get(reverse("exams:series_syllabus", args=[self.neet_series.pk]) + "?download=1")
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        self.assertIn("-syllabus.pdf", download["Content-Disposition"])

    def test_another_track_cannot_read_it(self):
        response = self.student_client().get(
            reverse("exams:series_syllabus", args=[self.neet_series.pk]))
        self.assertEqual(response.status_code, 404)

    def test_a_logged_out_visitor_is_sent_to_login(self):
        response = Client().get(reverse("exams:series_syllabus", args=[self.neet_series.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_a_missing_file_is_a_404_not_a_500(self):
        os.unlink(self.neet_series.syllabus_pdf.path)
        response = self.neet_client().get(
            reverse("exams:series_syllabus", args=[self.neet_series.pk]))
        self.assertEqual(response.status_code, 404)
