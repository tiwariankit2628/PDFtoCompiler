"""Page-wise library: upload, access rule, reading and answering."""
import os
import tempfile
import uuid

import pymupdf as fitz
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret, key_fingerprint
from apps.core.models import FounderAccess
from apps.exams.models import SeriesSlot, TestSeries
from apps.payments.models import CreditGrant, PackCheckout, PackPayment, SeriesAccess
from apps.questions.models import Question

from .access import has_library_access
from .models import LibraryAnswer, LibraryChapter

KEY = Fernet.generate_key().decode()
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticLibraryPassword987!"
FREE = "Page one of the chapter"
LOCKED = "Page three of the chapter"


def chapter_pdf(pages=3):
    document = fitz.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 100), f"Page {index + 1} of the chapter", fontsize=14)
    data = document.write()
    document.close()
    return data


@override_settings(
    DEBUG=True,
    FOUNDER_TOTP_ENCRYPTION_KEY=KEY,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    ALLOW_TEST_PAYMENT_CREDITS=False,
    LIBRARY_FREE_PAGES=1,
)
class LibraryTestCase(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="library-")
        self.addCleanup(self._tmp.cleanup)
        self.override = override_settings(
            MEDIA_ROOT=os.path.join(self._tmp.name, "media"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self._tmp.name, "private"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.founder = User.objects.create_superuser(
            "library-founder", "library-founder@example.test", PASSWORD)
        FounderAccess.objects.create(user=self.founder, is_enabled=True,
                                     encrypted_totp_secret=encrypt_secret(SECRET))
        self.student = User.objects.create_user(
            "library-student", "library-student@example.test", PASSWORD,
            role=User.Roles.STUDENT, exam_track="neet")
        self.other_student = User.objects.create_user(
            "library-other", "library-other@example.test", PASSWORD,
            role=User.Roles.STUDENT, exam_track="neet")

    # -- helpers ---------------------------------------------------------
    def unlocked(self):
        client = Client()
        client.force_login(self.founder)
        session = client.session
        session["founder_step_up"] = {
            "verified_at": int(timezone.now().timestamp()),
            "user_id": self.founder.pk,
            "access_version": str(self.founder.founder_access.access_version),
            "key_fingerprint": key_fingerprint(),
        }
        session.save()
        return client

    def student_client(self, user=None):
        client = Client()
        client.force_login(user or self.student)
        return client

    def upload_chapter(self, pages=3, **overrides):
        data = {"track": "neet", "subject": "Biology", "class_level": "12",
                "number": "6", "title": "Molecular Basis of Inheritance",
                "pdf_file": SimpleUploadedFile("chapter.pdf", chapter_pdf(pages),
                                               content_type="application/pdf")}
        data.update(overrides)
        response = self.unlocked().post(reverse("founder:library"), data)
        self.assertEqual(response.status_code, 302)
        return LibraryChapter.objects.latest("pk")

    def add_question(self, page, correct="B"):
        values = {"action": "add", "question_text": f"Which line is printed on page {page.sequence}?",
                  "option_a": "Page two of the chapter", "option_b": f"Page {page.sequence} of the chapter",
                  "option_c": "Nothing is printed", "option_d": "Only the chapter title",
                  "correct": correct}
        response = self.unlocked().post(reverse("founder:library_page", args=[page.pk]), values)
        self.assertEqual(response.status_code, 302)
        return Question.objects.latest("pk")


class FounderLibraryTests(LibraryTestCase):
    def test_upload_renders_every_page_and_keeps_the_pdf_private(self):
        chapter = self.upload_chapter(pages=3)
        self.assertEqual(chapter.page_count, 3)
        self.assertEqual(list(chapter.pages.values_list("sequence", flat=True)), [1, 2, 3])
        for page in chapter.pages.all():
            self.assertTrue(page.image, f"page {page.sequence} has no image")
            self.assertIn("of the chapter", page.text)

    def test_founder_pages_need_the_step_up_session(self):
        anonymous = Client()
        anonymous.force_login(self.founder)
        response = anonymous.get(reverse("founder:library"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("verify", response["Location"])

    def test_a_page_question_is_saved_with_its_key(self):
        chapter = self.upload_chapter()
        page = chapter.pages.get(sequence=1)
        question = self.add_question(page)
        self.assertEqual(page.links.count(), 1)
        self.assertEqual(question.options.count(), 4)
        self.assertEqual([option.option_key for option in question.options.filter(is_correct=True)], ["B"])

    def test_every_founder_screen_renders(self):
        chapter = self.upload_chapter()
        page = chapter.pages.get(sequence=1)
        self.add_question(page)
        client = self.unlocked()
        for url in (reverse("founder:library"), reverse("founder:library_chapter", args=[chapter.pk]),
                    reverse("founder:library_page", args=[page.pk])):
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 200)
        image = client.get(reverse("founder:library_page_image", args=[page.pk]))
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image["Content-Type"], "image/jpeg")

    def test_hidden_chapter_is_not_listed_to_students(self):
        library = self.upload_chapter()
        library.is_active = False
        library.save(update_fields=["is_active"])
        response = self.student_client().get(reverse("library:index"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Molecular Basis of Inheritance")


class LibraryAccessTests(LibraryTestCase):
    def test_without_a_series_nothing_beyond_the_sample_is_unlocked(self):
        self.assertFalse(has_library_access(self.student))

    def test_a_paid_series_on_the_same_track_unlocks_the_library(self):
        series = TestSeries.objects.create(title="NEET Pro", track="neet", subject="Biology",
                                           expected_tests=2, free_test_count=1,
                                           price_paise=29900, is_active=True)
        SeriesSlot.objects.create(series=series, position=1)
        checkout = PackCheckout.objects.create(
            user=self.student, product="series", series=series, product_name=series.title,
            amount_paise=series.price_paise, units=1, status=PackCheckout.Status.PAID)
        PackPayment.objects.create(checkout=checkout, provider_payment_id=f"pay_{uuid.uuid4().hex}",
                                   amount_paise=series.price_paise)
        self.assertTrue(has_library_access(self.student))

    def test_a_real_series_grant_unlocks_the_library(self):
        series = TestSeries.objects.create(title="NEET Grant Series", track="neet", subject="Biology",
                                           expected_tests=2, free_test_count=1,
                                           price_paise=29900, is_active=True)
        checkout = PackCheckout.objects.create(
            user=self.student, product="series", series=series, product_name=series.title,
            amount_paise=series.price_paise, units=1, status=PackCheckout.Status.PAID)
        CreditGrant.objects.create(checkout=checkout, user=self.student, product="series",
                                   units=1, remaining=1, is_test=False)
        self.assertTrue(has_library_access(self.student))

    def test_complimentary_access_unlocks_it_without_a_payment(self):
        series = TestSeries.objects.create(title="NEET Scholarship", track="neet", subject="Biology",
                                           expected_tests=2, free_test_count=1,
                                           price_paise=29900, is_active=True)
        SeriesAccess.objects.create(user=self.student, series=series, granted_by=self.founder,
                                    reason="scholarship")
        self.assertTrue(has_library_access(self.student))

    def test_a_series_on_another_track_does_not_unlock_it(self):
        series = TestSeries.objects.create(title="JEE Pro", track="jee", subject="Physics",
                                           expected_tests=2, free_test_count=1,
                                           price_paise=29900, is_active=True)
        SeriesAccess.objects.create(user=self.student, series=series, granted_by=self.founder,
                                    reason="support")
        self.assertFalse(has_library_access(self.student))


class StudentLibraryTests(LibraryTestCase):
    def test_sample_page_is_readable_and_later_pages_stay_locked(self):
        chapter = self.upload_chapter()
        self.add_question(chapter.pages.get(sequence=1))
        self.add_question(chapter.pages.get(sequence=3), correct="C")
        client = self.student_client()

        listing = client.get(reverse("library:index"))
        self.assertContains(listing, "Molecular Basis of Inheritance")

        chapter_page = client.get(reverse("library:chapter", args=[chapter.pk]))
        self.assertContains(chapter_page, "Free")
        self.assertContains(chapter_page, "Locked")

        first = client.get(reverse("library:page", args=[chapter.pages.get(sequence=1).pk]))
        self.assertContains(first, "Which line is printed on page 1?")
        library_page = chapter.pages.get(sequence=3)
        locked = client.get(reverse("library:page", args=[library_page.pk]))
        self.assertContains(locked, "This page is locked.")
        self.assertNotContains(locked, "Which line is printed on page 3?")

    def test_locked_page_image_is_never_served(self):
        chapter = self.upload_chapter()
        client = self.student_client()
        free_page = chapter.pages.get(sequence=1)
        locked_page = chapter.pages.get(sequence=3)
        self.assertEqual(client.get(reverse("library:page_image", args=[free_page.pk])).status_code, 200)
        self.assertEqual(client.get(reverse("library:page_image", args=[locked_page.pk])).status_code, 404)

    def test_answering_records_the_last_choice_and_its_correctness(self):
        chapter = self.upload_chapter()
        page = chapter.pages.get(sequence=1)
        question = self.add_question(page)
        client = self.student_client()

        client.post(reverse("library:page", args=[page.pk]), {"question": question.pk, "option": "A"})
        answer = LibraryAnswer.objects.get(user=self.student, question=question)
        self.assertFalse(answer.is_correct)

        client.post(reverse("library:page", args=[page.pk]), {"question": question.pk, "option": "B"})
        answer.refresh_from_db()
        self.assertTrue(answer.is_correct)
        self.assertEqual(LibraryAnswer.objects.filter(user=self.student).count(), 1)

        page_response = client.get(reverse("library:page", args=[page.pk]))
        self.assertContains(page_response, "Correct.")

    def test_paid_student_reads_every_page(self):
        chapter = self.upload_chapter()
        locked_page = chapter.pages.get(sequence=3)
        self.add_question(locked_page, correct="C")
        series = TestSeries.objects.create(title="NEET Pro", track="neet", subject="Biology",
                                           expected_tests=2, free_test_count=1,
                                           price_paise=29900, is_active=True)
        SeriesAccess.objects.create(user=self.student, series=series, granted_by=self.founder,
                                    reason="partner")
        client = self.student_client()
        response = client.get(reverse("library:page", args=[locked_page.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Which line is printed on page 3?")
        self.assertEqual(client.get(reverse("library:page_image", args=[locked_page.pk])).status_code, 200)

    def test_another_students_answer_is_not_shown(self):
        chapter = self.upload_chapter()
        page = chapter.pages.get(sequence=1)
        question = self.add_question(page)
        self.student_client().post(reverse("library:page", args=[page.pk]),
                                   {"question": question.pk, "option": "B"})
        other = self.student_client(self.other_student).get(reverse("library:page", args=[page.pk]))
        self.assertNotContains(other, "Correct.")
