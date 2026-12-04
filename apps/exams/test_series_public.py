"""Public series pages: readable without login, and never leaking paid content.

Readiness is the real gate (``slot_ready``); the tests patch only that check so
the page's own filtering, copy and leak-safety can be verified without building
a full private snapshot.
"""
import os
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.library.models import LibraryChapter, LibraryPage
from apps.questions.models import AnswerStatus, Question, QuestionOption
from .models import Category, Exam, ExamAttempt, ExamQuestion, SeriesSlot, TestSeries


def make_exam(category, creator, title="NEET Full Mock 01", status=Exam.ExamStatus.PUBLISHED,
              duration=180, target="neet"):
    exam = Exam.objects.create(
        slug=f"public-{title.lower().replace(' ', '-')}",
        title=title, category=category, creator=creator, status=status,
        subject="Physics" if target != "neet" else "Biology",
        target_exam="JEE" if target != "neet" else "NEET",
        target_type="jee_main" if target != "neet" else "neet",
        duration_minutes=duration, total_marks=Decimal("4.00"),
        passing_percentage=Decimal("40.00"), is_private_practice=False,
        is_classroom_only=False, description="Full length mock",
    )
    question = Question.objects.create(
        category=category, target_type="jee_main" if target != "neet" else "neet",
        subject="Physics" if target != "neet" else "Biology",
        question_text="SECRET PAID STEM do not publish this line",
        question_type=Question.QuestionType.MCQ_SINGLE,
        answer_status=AnswerStatus.MANUALLY_VERIFIED, creator=creator,
        is_classroom_snapshot=True,
    )
    QuestionOption.objects.create(question=question, option_key="A", option_text="SECRET OPTION A",
                                  is_correct=True, order=0)
    QuestionOption.objects.create(question=question, option_key="B", option_text="SECRET OPTION B",
                                  order=1)
    ExamQuestion.objects.create(exam=exam, question=question, order=1, section="Biology",
                                positive_marks=Decimal("4.00"), negative_marks=Decimal("1.00"))
    return exam


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PublicSeriesPageTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(self.root.name, "media"),
            STATIC_ROOT=os.path.join(self.root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private"),
        ))
        self.owner = User.objects.create_user("public-owner", email="o@example.test", role="ADMIN")
        self.student = User.objects.create_user("public-student", email="s@example.test",
                                                role="STUDENT", exam_track="neet")
        self.category = Category.objects.create(name="Public fixtures", slug="public-fixtures")
        self.series = TestSeries.objects.create(
            title="NEET 2027 Pro Series", track="neet", subject="Biology",
            description="Weekly full-length mocks", expected_tests=2, free_test_count=1,
            price_paise=29900, is_active=True)
        self.slot = SeriesSlot.objects.create(series=self.series, position=1)
        self.slot2 = SeriesSlot.objects.create(series=self.series, position=2)
        self.exam = make_exam(self.category, self.owner)
        self.slot.exam = self.exam
        self.slot.save(update_fields=["exam"])

    def test_the_card_shows_the_price_per_test(self):
        """Rs 299 for 24 tests must not be read as "Rs 299 for one test"."""
        self.series.expected_tests = 24
        self.series.save(update_fields=["expected_tests"])
        page = self.client.get(reverse("public_series"))
        self.assertContains(page, "₹12 per test")

    def test_a_free_series_never_shows_a_per_test_price(self):
        self.series.price_paise = 0
        self.series.save(update_fields=["price_paise"])
        page = self.client.get(reverse("public_series"))
        self.assertNotContains(page, "per test")

    def test_public_catalog_is_open_without_login(self):
        response = self.client.get(reverse("public_series"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NEET 2027 Pro Series")
        self.assertContains(response, "FREE TEST")

    def test_a_series_without_a_ready_test_is_not_advertised(self):
        # A series whose only slot is still a draft is not a product yet.
        self.exam.status = Exam.ExamStatus.DRAFT
        self.exam.save(update_fields=["status"])
        response = self.client.get(reverse("public_series"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "NEET 2027 Pro Series")
        self.assertEqual(self.client.get(reverse("public_series_detail", args=[self.series.pk])).status_code,
                         404)

    def test_inactive_series_disappears_from_the_public_pages(self):
        self.series.is_active = False
        self.series.save(update_fields=["is_active"])
        self.assertNotContains(self.client.get(reverse("public_series")), "NEET 2027 Pro Series")
        self.assertEqual(
            self.client.get(reverse("public_series_detail", args=[self.series.pk])).status_code, 404)

    def test_detail_shows_the_offer_but_never_the_paid_content(self):
        response = self.client.get(reverse("public_series_detail", args=[self.series.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("NEET Full Mock 01", body)
        self.assertIn("₹299", body)
        self.assertIn("FIRST TEST FREE", body)
        self.assertIn("Create a free account", body)
        # Nothing a candidate should only see after paying.
        self.assertNotIn("SECRET PAID STEM", body)
        self.assertNotIn("SECRET OPTION", body)
        self.assertNotIn("/pdf/", body)
        self.assertNotIn("SECRET", body)
        self.assertNotIn("is_correct", body)

    def test_logged_in_student_sees_the_unlock_call_to_action(self):
        self.client.force_login(self.student)
        with patch("apps.exams.series_public.series_on_sale", return_value=True):
            response = self.client.get(reverse("public_series_detail", args=[self.series.pk]))
        self.assertContains(response, "Unlock this series")
        self.assertContains(response, "Checkout opens on the series page")

    def test_a_second_series_still_shows_after_one_goes_dark(self):
        other = TestSeries.objects.create(title="JEE 2027 Sprint", track="jee", subject="Physics",
                                          expected_tests=1, free_test_count=1,
                                          price_paise=29900, is_active=True)
        SeriesSlot.objects.create(series=other, position=1,
                                  exam=make_exam(self.category, self.owner,
                                                 title="JEE Full Mock 01", target="jee"))
        self.series.is_active = False
        self.series.save(update_fields=["is_active"])
        response = self.client.get(reverse("public_series"))
        self.assertContains(response, "JEE 2027 Sprint")
        self.assertNotContains(response, "NEET 2027 Pro Series")

    def test_library_pages_are_counted_in_the_offer(self):
        chapter = LibraryChapter.objects.create(
            track="neet", subject="Biology", class_level=12, number=6,
            title="Molecular Basis of Inheritance", source_pdf=SimpleUploadedFile(
                "c.pdf", b"%PDF-1.4 placeholder", content_type="application/pdf"),
            created_by=self.owner, page_count=1)
        LibraryPage.objects.create(chapter=chapter, sequence=1, text="page one")
        response = self.client.get(reverse("public_series_detail", args=[self.series.pk]))
        body = response.content.decode()
        self.assertIn("NCERT library", body)
        self.assertIn("1 pages on NEET", body)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SeriesResultUpsellTests(TestCase):
    """The offer after the free test: honest, price-backed, never an access grant."""

    def setUp(self):
        self.owner = User.objects.create_user("upsell-owner", email="uo@example.test", role="ADMIN")
        self.student = User.objects.create_user("upsell-student", email="us@example.test",
                                               role="STUDENT", exam_track="neet")
        self.category = Category.objects.create(name="Upsell fixtures", slug="upsell-fixtures")
        self.series = TestSeries.objects.create(title="NEET Upsell Series", track="neet",
                                                expected_tests=2, free_test_count=1,
                                                price_paise=29900, is_active=True)
        self.first = SeriesSlot.objects.create(series=self.series, position=1,
                                               exam=make_exam(self.category, self.owner,
                                                              title="NEET Upsell 01"))
        SeriesSlot.objects.create(series=self.series, position=2,
                                  exam=make_exam(self.category, self.owner, title="NEET Upsell 02"))
        self.attempt = ExamAttempt.objects.create(exam=self.first.exam, student=self.student)

    def upsell(self, attempt=None, series_flag=True, user=None):
        from .views_analytics import StudentResultDetailView
        return StudentResultDetailView._series_upsell(attempt or self.attempt, series_flag,
                                                      user or self.student)

    def test_free_test_result_offers_the_rest_of_the_series(self):
        payload = self.upsell()
        self.assertIsNotNone(payload)
        self.assertEqual(payload["series"].pk, self.series.pk)
        self.assertEqual(payload["remaining"], 1)

    def test_no_upsell_for_a_paid_series_the_student_already_owns(self):
        from apps.payments.models import CreditGrant, PackCheckout
        checkout = PackCheckout.objects.create(
            user=self.student, product="series", series=self.series,
            product_name=self.series.title, amount_paise=self.series.price_paise,
            units=1, status=PackCheckout.Status.PAID)
        CreditGrant.objects.create(checkout=checkout, user=self.student, product="series",
                                   units=1, remaining=1, is_test=False)
        self.assertIsNone(self.upsell())

    def test_no_upsell_on_a_free_series_or_for_someone_else(self):
        self.series.price_paise = 0
        self.series.save(update_fields=["price_paise"])
        self.assertIsNone(self.upsell())

        self.series.price_paise = 29900
        self.series.save(update_fields=["price_paise"])
        other = User.objects.create_user("upsell-other", email="uot@example.test", role="STUDENT",
                                         exam_track="neet")
        self.assertIsNone(self.upsell(user=other))

    def test_no_upsell_for_classroom_or_teacher_results(self):
        self.assertIsNone(self.upsell(series_flag=False))
        teacher = User.objects.create_user("upsell-teacher", email="ut@example.test", role="TEACHER")
        self.assertIsNone(self.upsell(user=teacher))

    def test_upsell_never_grants_access_by_itself(self):
        from apps.payments.packs import has_series_access
        self.upsell()
        self.assertFalse(has_series_access(self.student, self.series))
