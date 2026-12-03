"""Founder test-studio behaviour: create, review, run and control every card."""
import os
import tempfile
import uuid
from decimal import Decimal
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret, key_fingerprint
from apps.core.models import AuditLog, FounderAccess
from apps.exams.models import (Category, Exam, ExamAttempt, ExamQuestion, ExamResponse,
                               SeriesSlot, TestSeries)
from apps.questions.models import AnswerStatus, Question, QuestionOption

KEY = Fernet.generate_key().decode()
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticStudioPassword987!"


@override_settings(
    DEBUG=True,
    FOUNDER_TOTP_ENCRYPTION_KEY=KEY,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    ALLOW_TEST_PAYMENT_CREDITS=False,
    RAZORPAY_KEY_ID="",
    RAZORPAY_KEY_SECRET="",
)
class StudioTestCase(TestCase):
    """Base with an unlocked founder session and a matching student."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="studio-")
        self.addCleanup(self._tmp.cleanup)
        self.override = override_settings(
            MEDIA_ROOT=os.path.join(self._tmp.name, "media"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self._tmp.name, "private"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.founder = User.objects.create_superuser(
            "studio-founder", "studio-founder@example.test", PASSWORD)
        FounderAccess.objects.create(user=self.founder, is_enabled=True,
                                     encrypted_totp_secret=encrypt_secret(SECRET))
        self.student = User.objects.create_user(
            "studio-student", "studio-student@example.test", PASSWORD,
            role=User.Roles.STUDENT, exam_track="jee")
        self.category = Category.objects.create(name="General", slug="general")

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

    def student_client(self):
        client = Client()
        client.force_login(self.student)
        return client

    def make_series(self, tests=4, free=1, price_paise=29900, active=False):
        series = TestSeries.objects.create(
            title="JEE Studio Series", track="jee", subject="Physics",
            expected_tests=tests, free_test_count=free, price_paise=price_paise,
            release_mode=TestSeries.ReleaseMode.INCREMENTAL, is_active=active)
        SeriesSlot.objects.bulk_create([
            SeriesSlot(series=series, position=position) for position in range(1, tests + 1)])
        return series

    def make_ready_exam(self, slot, title=None, attach=True):
        exam = Exam.objects.create(
            slug=f"studio-{slot.pk}-{uuid.uuid4().hex}", title=title or f"Test {slot.position}",
            category=self.category, creator=self.founder, status=Exam.ExamStatus.PUBLISHED,
            subject="Physics", target_exam="JEE", target_type="jee_main",
            is_free=slot.position <= slot.series.free_test_count, duration_minutes=60,
            total_marks=Decimal("4.00"), passing_percentage=Decimal("40.00"),
            shuffle_questions=False, shuffle_options=False, image_first_mode=False,
            strict_exam_mode=False, show_result_immediately=True, allow_review_answers=True,
            description="Studio test",
        )
        question = Question.objects.create(
            category=self.category, target_type="jee_main", subject="Physics",
            question_text="Which value equals 4/1?", question_type=Question.QuestionType.MCQ_SINGLE,
            answer_status=AnswerStatus.MANUALLY_VERIFIED, creator=self.founder,
            is_classroom_snapshot=True,
        )
        QuestionOption.objects.create(question=question, option_key="A", option_text="3", order=0)
        QuestionOption.objects.create(question=question, option_key="B", option_text="4",
                                      is_correct=True, order=1)
        ExamQuestion.objects.create(exam=exam, question=question, order=1, section="Physics",
                                    positive_marks=Decimal("4.00"), negative_marks=Decimal("1.00"))
        exam.recalculate_marks()
        if attach:
            slot.exam = exam
            slot.save(update_fields=["exam"])
        return exam


class SeriesCreationTests(StudioTestCase):
    def test_create_page_is_rendered_with_csrf_and_creates_numbered_slots(self):
        client = self.unlocked()
        page = client.get(reverse("founder:admin_series_create"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "csrfmiddlewaretoken")

        response = client.post(reverse("founder:admin_series_create"), {
            "title": "Sixteen week JEE series", "track": "jee", "subject": "Physics",
            "description": "Weekly tests", "expected_tests": "16", "free_test_count": "1",
            "price": "299.00", "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
        })
        self.assertEqual(response.status_code, 302)
        series = TestSeries.objects.get(title="Sixteen week JEE series")
        self.assertFalse(series.is_active)
        self.assertEqual(series.price_paise, 29900)
        self.assertEqual(list(series.slots.values_list("position", flat=True)), list(range(1, 17)))
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_CREATED", user=self.founder).exists())

    def test_free_count_cannot_exceed_the_number_of_slots(self):
        client = self.unlocked()
        response = client.post(reverse("founder:admin_series_create"), {
            "title": "Broken", "track": "jee", "expected_tests": "4", "free_test_count": "9",
            "price": "0", "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Free tests cannot exceed the number of test slots.")
        self.assertFalse(TestSeries.objects.filter(title="Broken").exists())

    def test_students_can_never_reach_the_studio(self):
        series = self.make_series()
        client = self.student_client()
        urls = [
            reverse("founder:admin_series"),
            reverse("founder:admin_series_create"),
            reverse("founder:admin_series_detail", args=[series.pk]),
            reverse("founder:admin_series_edit", args=[series.pk]),
            reverse("founder:admin_slot_preview", args=[series.pk, series.slots.first().pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertIn(client.get(url).status_code, (302, 403, 404))

    def test_founder_without_step_up_is_sent_to_verification(self):
        client = Client()
        client.force_login(self.founder)
        response = client.get(reverse("founder:admin_series"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("founder:verify"), response["Location"])

    def test_edit_resizes_trailing_empty_slots_but_not_worked_ones(self):
        series = self.make_series(tests=4)
        client = self.unlocked()
        response = client.post(reverse("founder:admin_series_edit", args=[series.pk]), {
            "title": series.title, "track": "jee", "subject": "Physics", "description": "",
            "expected_tests": "6", "free_test_count": "1", "price": "299.00",
            "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(series.slots.count(), 6)

        slot = series.slots.get(position=6)
        self.make_ready_exam(slot)
        response = client.post(reverse("founder:admin_series_edit", args=[series.pk]), {
            "title": series.title, "track": "jee", "subject": "Physics", "description": "",
            "expected_tests": "4", "free_test_count": "1", "price": "299.00",
            "release_mode": TestSeries.ReleaseMode.INCREMENTAL,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Remove or review the PDF/test in the last slots")
        self.assertEqual(series.slots.count(), 6)


class StudioPagesTests(StudioTestCase):
    def test_catalogue_and_detail_pages_render_every_control(self):
        series = self.make_series(tests=3)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.unlocked()

        catalogue = client.get(reverse("founder:admin_series"))
        self.assertEqual(catalogue.status_code, 200)
        self.assertContains(catalogue, series.title)
        self.assertContains(catalogue, "Manage")

        detail = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertEqual(detail.status_code, 200)
        for text in ("Preview &amp; keys", "Run test", "Results", "Close test", "Upload PDF",
                     "Edit settings", "Publish series"):
            with self.subTest(text=text):
                self.assertContains(detail, text)

        settings = client.get(reverse("founder:admin_series_edit", args=[series.pk]))
        self.assertEqual(settings.status_code, 200)
        self.assertContains(settings, "Save series settings")


class SlotControlTests(StudioTestCase):
    def test_open_close_and_detach_lifecycle(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot)
        client = self.unlocked()

        client.post(reverse("founder:admin_slot_action", args=[series.pk, slot.pk]), {"action": "close"})
        exam.refresh_from_db()
        self.assertEqual(exam.status, Exam.ExamStatus.DRAFT)

        client.post(reverse("founder:admin_slot_action", args=[series.pk, slot.pk]), {"action": "open"})
        exam.refresh_from_db()
        self.assertEqual(exam.status, Exam.ExamStatus.PUBLISHED)

        # A live series refuses to lose a published card.
        series.is_active = True
        series.save(update_fields=["is_active"])
        client.post(reverse("founder:admin_slot_action", args=[series.pk, slot.pk]), {"action": "detach"})
        slot.refresh_from_db()
        self.assertIsNotNone(slot.exam_id)

        series.is_active = False
        series.save(update_fields=["is_active"])
        client.post(reverse("founder:admin_slot_action", args=[series.pk, slot.pk]), {"action": "detach"})
        slot.refresh_from_db()
        self.assertIsNone(slot.exam_id)
        exam.refresh_from_db()
        self.assertEqual(exam.status, Exam.ExamStatus.DRAFT)
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_TEST_DETACHED").exists())

    def test_detach_is_refused_once_a_candidate_has_attempted(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot)
        ExamAttempt.objects.create(exam=exam, student=self.student, status="submitted")
        client = self.unlocked()
        client.post(reverse("founder:admin_slot_action", args=[series.pk, slot.pk]), {"action": "detach"})
        slot.refresh_from_db()
        self.assertEqual(slot.exam_id, exam.pk)

    def test_preview_shows_keys_and_private_assets_only_to_the_founder(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.unlocked()
        page = client.get(reverse("founder:admin_slot_preview", args=[series.pk, slot.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Which value equals 4/1?")
        self.assertContains(page, "correct")
        self.assertContains(page, "Run this test now")

        student = self.student_client()
        self.assertIn(student.get(reverse("founder:admin_slot_preview", args=[series.pk, slot.pk])).status_code,
                      (302, 403, 404))

    def test_settings_and_results_pages_are_founder_only(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.unlocked()
        self.assertEqual(client.get(reverse("founder:admin_slot_settings", args=[series.pk, slot.pk])).status_code, 200)
        self.assertEqual(client.get(reverse("founder:admin_slot_results", args=[series.pk, slot.pk])).status_code, 200)
        student = self.student_client()
        for name in ("founder:admin_slot_settings", "founder:admin_slot_results"):
            with self.subTest(name=name):
                self.assertIn(student.get(reverse(name, args=[series.pk, slot.pk])).status_code,
                              (302, 403, 404))


class SlotAttachTests(StudioTestCase):
    def test_existing_reviewed_test_can_be_placed_on_an_empty_card(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot, title="Reviewed standalone", attach=False)
        client = self.unlocked()
        page = client.get(reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]))
        self.assertContains(page, "Or use a test you already reviewed")

        response = client.post(reverse("founder:admin_slot_attach", args=[series.pk, slot.pk]),
                               {"exam_id": str(exam.pk)})
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(slot.exam_id, exam.pk)
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_TEST_ATTACHED").exists())

    def test_attach_refuses_an_exam_with_attempts(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot, attach=False)
        ExamAttempt.objects.create(exam=exam, student=self.student, status="submitted")
        client = self.unlocked()
        client.post(reverse("founder:admin_slot_attach", args=[series.pk, slot.pk]),
                    {"exam_id": str(exam.pk)})
        slot.refresh_from_db()
        self.assertIsNone(slot.exam_id)


class FounderTrialTests(StudioTestCase):
    def test_trial_attempt_is_private_and_excluded_from_candidate_results(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot)
        client = self.unlocked()

        response = client.post(reverse("founder:admin_slot_take", args=[series.pk, slot.pk]))
        self.assertEqual(response.status_code, 302)
        attempt = ExamAttempt.objects.get(exam=exam, student=self.founder)
        self.assertTrue(attempt.is_preview)
        self.assertEqual(attempt.responses.count(), 1)
        self.assertIn(reverse("exams:exam_session", args=[attempt.attempt_uuid]), response["Location"])

        # The real CBT interface is reachable for the founder's own attempt.
        session = client.get(reverse("exams:exam_session", args=[attempt.attempt_uuid]))
        self.assertEqual(session.status_code, 200)
        self.assertNotContains(session, "is_correct")

        results = client.get(reverse("founder:admin_slot_results", args=[series.pk, slot.pk]))
        self.assertContains(results, "Founder trial runs")

        # A trial never enters the candidate cohort.
        from apps.exams.analytics import compute_exam_institutional_analytics
        attempt.status = ExamAttempt.AttemptStatus.SUBMITTED
        attempt.score_obtained = 4
        attempt.percentage = 100
        attempt.submitted_at = timezone.now()
        attempt.save()
        self.assertEqual(compute_exam_institutional_analytics(exam)["total_attempts"], 0)

        discard = client.post(reverse("founder:admin_trial_discard", args=[attempt.attempt_uuid]))
        self.assertEqual(discard.status_code, 302)
        self.assertFalse(ExamAttempt.objects.filter(exam=exam, student=self.founder).exists())

    def test_second_trial_replaces_the_first_and_closed_tests_cannot_run(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot)
        client = self.unlocked()
        client.post(reverse("founder:admin_slot_take", args=[series.pk, slot.pk]))
        client.post(reverse("founder:admin_slot_take", args=[series.pk, slot.pk]))
        self.assertEqual(ExamAttempt.objects.filter(exam=exam, student=self.founder, is_preview=True).count(), 1)

        exam.status = Exam.ExamStatus.DRAFT
        exam.save(update_fields=["status"])
        client.post(reverse("founder:admin_slot_take", args=[series.pk, slot.pk]))
        self.assertEqual(ExamAttempt.objects.filter(exam=exam, student=self.student).count(), 0)


class StudentFlowTests(StudioTestCase):
    def test_published_free_card_can_be_started_by_a_student(self):
        series = self.make_series(active=True)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.student_client()

        catalog = client.get(reverse("exams:series"))
        self.assertContains(catalog, series.title)
        detail = client.get(reverse("exams:series_detail", args=[series.pk]))
        self.assertContains(detail, "Start test")

        response = client.post(reverse("exams:exam_start", args=[slot.exam.slug]))
        self.assertEqual(response.status_code, 302)
        attempt = ExamAttempt.objects.get(exam=slot.exam, student=self.student)
        self.assertFalse(attempt.is_preview)

    def test_paid_card_requires_series_access(self):
        series = self.make_series(active=True, free=1)
        slot = series.slots.get(position=2)
        self.make_ready_exam(slot)
        client = self.student_client()
        response = client.post(reverse("exams:exam_start", args=[slot.exam.slug]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ExamAttempt.objects.filter(exam=slot.exam, student=self.student).exists())

    def test_hidden_series_is_not_visible_to_students(self):
        series = self.make_series(active=False)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.student_client()
        self.assertNotContains(client.get(reverse("exams:series")), series.title)
        self.assertEqual(client.get(reverse("exams:series_detail", args=[series.pk])).status_code, 404)

    def test_publish_hide_and_delete_rules(self):
        series = self.make_series()
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.unlocked()

        # Publishing without any test is refused.
        empty = self.make_series(tests=2)
        client.post(reverse("founder:admin_series_publish", args=[empty.pk]), {"action": "publish"})
        empty.refresh_from_db()
        self.assertFalse(empty.is_active)

        client.post(reverse("founder:admin_series_publish", args=[series.pk]), {"action": "publish"})
        series.refresh_from_db()
        self.assertTrue(series.is_active)

        client.post(reverse("founder:admin_series_publish", args=[series.pk]), {"action": "unpublish"})
        series.refresh_from_db()
        self.assertFalse(series.is_active)
        self.assertTrue(series.slots.filter(exam__isnull=False).exists())

        # A series holding a test can never be deleted.
        client.post(reverse("founder:admin_series_delete", args=[series.pk]))
        self.assertTrue(TestSeries.objects.filter(pk=series.pk).exists())

        # An empty draft can be deleted.
        client.post(reverse("founder:admin_series_delete", args=[empty.pk]))
        self.assertFalse(TestSeries.objects.filter(pk=empty.pk).exists())


class StudioUploadFlowTests(StudioTestCase):
    def test_upload_review_publish_and_student_start_from_the_studio(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.questions.test_jee_main_workflow import jee_style_pdf

        series = self.make_series(tests=2, free=1)
        slot = series.slots.get(position=1)
        client = self.unlocked()

        missing = client.get(reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]))
        self.assertContains(missing, "Upload &amp; extract locally")

        upload = client.post(reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]), {
            "title": "Studio chapter paper", "subject": "Physics", "target_type": "jee_main",
            "image_first": "on",
            "pdf_file": SimpleUploadedFile("studio.pdf", jee_style_pdf(), content_type="application/pdf"),
        })
        self.assertEqual(upload.status_code, 302)
        slot.refresh_from_db()
        self.assertIsNotNone(slot.source_paper_id)
        paper = slot.source_paper
        self.assertTrue(paper.private_pdf_file)
        self.assertFalse(paper.pdf_file)
        self.assertGreater(paper.extracted_questions.count(), 0)

        review_url = reverse("founder:admin_slot_review",
                             args=[series.pk, slot.pk, slot.source_paper_id])
        review = client.get(review_url)
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, "Create the reviewed test")
        # One original image per question: the full-question crop is the only
        # image shown, and every supplementary crop is folded away.
        html = review.content.decode()
        included = paper.extracted_questions.filter(include_in_practice=True).count()
        self.assertEqual(html.count('class="founder-main-crop"'), included)
        self.assertEqual(html.count("Original PDF crop"), included)
        self.assertNotIn("Original question region saved as a source image", html.split("<details")[0])

        publish = client.post(review_url, {
            "duration_minutes": 25, "answer_key_text": "1:A, 2:876.25, 3:-2.5, 4:0, 5:B",
            "confirm_review": "on", "acknowledge_images": "on",
            "acknowledge_review": "on", "acknowledge_unassigned": "on",
        })
        self.assertEqual(publish.status_code, 302)
        slot.refresh_from_db()
        self.assertIsNotNone(slot.exam_id)
        exam = slot.exam
        self.assertEqual(exam.status, Exam.ExamStatus.PUBLISHED)
        # The studio now shows the cards it created and offers a trial run.
        preview = client.get(reverse("founder:admin_slot_preview", args=[series.pk, slot.pk]))
        self.assertContains(preview, "Run this test now")

        # Publishing the series exposes only the reviewed card to matching students.
        client.post(reverse("founder:admin_series_publish", args=[series.pk]), {"action": "publish"})
        candidate = self.student_client()
        self.assertContains(candidate.get(reverse("exams:series")), series.title)
        detail = candidate.get(reverse("exams:series_detail", args=[series.pk]))
        self.assertContains(detail, "Start test")
        candidate.post(reverse("exams:exam_start", args=[exam.slug]))
        self.assertTrue(ExamAttempt.objects.filter(exam=exam, student=self.student,
                                                   is_preview=False).exists())


class StudentViewPreviewTests(StudioTestCase):
    """The founder must be able to see the student page without a student login."""

    def test_series_student_view_renders_for_the_owner(self):
        series = self.make_series(tests=3, free=1, active=True)
        self.make_ready_exam(series.slots.get(position=1))
        page = self.unlocked().get(reverse("founder:admin_series_student_view", args=[series.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Owner preview")
        self.assertContains(page, series.title)
        # Paid cards appear unlocked for the owner and the checkout is hidden.
        self.assertContains(page, "Open the test")
        self.assertNotContains(page, "Unlock series in test mode")

    def test_catalogue_preview_lists_published_series_without_a_student_role(self):
        series = self.make_series(tests=2, free=1, active=True)
        page = self.unlocked().get(reverse("founder:admin_student_catalog"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Owner preview")
        self.assertContains(page, series.title)

    def test_real_student_page_still_refuses_a_founder(self):
        series = self.make_series(tests=2, free=1, active=True)
        response = self.unlocked().get(reverse("exams:series_detail", args=[series.pk]))
        self.assertEqual(response.status_code, 403)


class ReviewCropGenerationTests(StudioTestCase):
    """A review page must never show a question without its printed region."""

    def test_missing_crops_are_rendered_once_and_kept(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.questions.test_jee_main_workflow import jee_style_pdf
        from apps.questions.models import QuestionPaperUpload
        client = self.unlocked()
        client.post(reverse("founder:pdf_upload"), {
            "title": "Crops", "subject": "Physics", "target_type": "jee_main",
            "pdf_file": SimpleUploadedFile("crops.pdf", jee_style_pdf(), content_type="application/pdf")})
        paper = QuestionPaperUpload.objects.get(title="Crops")
        url = reverse("founder:pdf_review", args=[paper.pk])
        first = client.get(url)
        self.assertEqual(first.status_code, 200)
        count = paper.figures.count()
        self.assertGreater(count, 0)
        for question in paper.extracted_questions.all():
            self.assertTrue(question.figures.exists(), f"Q{question.question_number} has no image")
        # A second visit must reuse the stored crops, not add duplicates.
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(paper.figures.count(), count)


class PublishedCardReplaceTests(StudioTestCase):
    """Replace the PDF of a card that already has a test, safely."""

    def _upload(self, client, series, slot, name="replacement.pdf", confirm=False):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.questions.test_jee_main_workflow import jee_style_pdf
        data = {"title": "Replacement paper", "subject": "Physics", "target_type": "jee_main",
                "image_first": "on", "replace": "1",
                "pdf_file": SimpleUploadedFile(name, jee_style_pdf(), content_type="application/pdf")}
        if confirm:
            data["confirm_paid_swap"] = "1"
        return client.post(
            reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]) + "?replace=1", data)

    def test_card_offers_replace_and_get_page_opens_for_a_published_test(self):
        series = self.make_series(tests=2, free=1, active=True)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        client = self.unlocked()
        detail = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertContains(detail, "Replace PDF")
        page = client.get(reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]) + "?replace=1")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "already has a published test")

    def test_replace_takes_the_old_test_off_the_card_and_starts_a_new_review(self):
        series = self.make_series(tests=2, free=1, active=True)
        slot = series.slots.get(position=1)
        old_exam = self.make_ready_exam(slot)
        client = self.unlocked()
        response = self._upload(client, series, slot)
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        old_exam.refresh_from_db()
        self.assertIsNone(slot.exam_id)
        self.assertEqual(old_exam.status, Exam.ExamStatus.DRAFT)  # kept, not deleted
        self.assertIsNotNone(slot.source_paper_id)
        self.assertTrue(AuditLog.objects.filter(description__contains="replace its paper").exists())

    def _pay_for_series(self, series, payer=None):
        from apps.payments.models import PackCheckout, PackPayment
        checker = payer or self.student
        checkout = PackCheckout.objects.create(
            user=checker, product="series", series=series, product_name=series.title,
            amount_paise=series.price_paise, units=1, status=PackCheckout.Status.PAID)
        PackPayment.objects.create(checkout=checkout, provider_payment_id=f"pay_{uuid.uuid4().hex}",
                                   amount_paise=series.price_paise)
        return checkout

    def test_paid_card_can_swap_its_paper_once_the_swap_is_confirmed(self):
        """A buyer of series access must not trap a paper that nobody attempted."""
        series = self.make_series(tests=2, free=1, active=True)
        slot = series.slots.get(position=2)  # paid card
        exam = self.make_ready_exam(slot)
        self._pay_for_series(series)
        client = self.unlocked()

        page = client.get(reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]) + "?replace=1")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "already paid for this series")
        self.assertContains(page, "confirm_paid_swap")

        refused = self._upload(client, series, slot, name="unconfirmed.pdf")
        self.assertEqual(refused.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(slot.exam_id, exam.pk)  # still published, nothing lost
        self.assertIsNone(slot.source_paper_id)

        confirmed = self._upload(client, series, slot, name="confirmed.pdf", confirm=True)
        self.assertEqual(confirmed.status_code, 302)
        slot.refresh_from_db()
        exam.refresh_from_db()
        self.assertIsNone(slot.exam_id)
        self.assertEqual(exam.status, Exam.ExamStatus.DRAFT)  # kept as a draft
        self.assertIsNotNone(slot.source_paper_id)
        audit = AuditLog.objects.filter(action="FOUNDER_SERIES_TEST_REPLACED").latest("id")
        self.assertIn("paid student", audit.description)

    def test_abandoned_checkout_does_not_freeze_a_paid_card(self):
        """Opening the payment window is not a purchase."""
        from apps.payments.models import PackCheckout
        series = self.make_series(tests=2, free=1, active=True)
        slot = series.slots.get(position=2)
        exam = self.make_ready_exam(slot)
        PackCheckout.objects.create(
            user=self.student, product="series", series=series, product_name=series.title,
            amount_paise=series.price_paise, units=1, status=PackCheckout.Status.CREATED)
        client = self.unlocked()
        response = self._upload(client, series, slot, name="abandoned.pdf")
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertIsNone(slot.exam_id)
        exam.refresh_from_db()
        self.assertEqual(exam.status, Exam.ExamStatus.DRAFT)

    def test_replace_refused_once_a_candidate_has_attempted(self):
        series = self.make_series(tests=2, free=1, active=True)
        slot = series.slots.get(position=1)
        exam = self.make_ready_exam(slot)
        ExamAttempt.objects.create(exam=exam, student=self.student, is_preview=False)
        client = self.unlocked()
        response = self._upload(client, series, slot)
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(slot.exam_id, exam.pk)  # untouched
        self.assertIsNone(slot.source_paper_id)


class StandalonePdfFlowTests(StudioTestCase):
    """The founder's "Create from PDF" flow must render and publish."""

    def test_upload_review_and_publish_a_standalone_test(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.questions.test_jee_main_workflow import jee_style_pdf
        client = self.unlocked()
        self.assertEqual(client.get(reverse("founder:pdf_upload")).status_code, 200)
        upload = client.post(reverse("founder:pdf_upload"), {
            "title": "Standalone chapter test", "subject": "Physics", "target_type": "jee_main",
            "pdf_file": SimpleUploadedFile("standalone.pdf", jee_style_pdf(), content_type="application/pdf"),
        })
        self.assertEqual(upload.status_code, 302)
        from apps.questions.models import QuestionPaperUpload
        paper = QuestionPaperUpload.objects.get(title="Standalone chapter test")
        review_url = reverse("founder:pdf_review", args=[paper.pk])
        review = client.get(review_url)
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, "Review every extracted question")

        questions = list(paper.extracted_questions.order_by("question_number"))
        # Every question must be reviewable against the paper as printed: a
        # text-mode question is rendered from its saved region on first view.
        page_html = review.content.decode()
        self.assertGreaterEqual(page_html.count("founder-main-crop"), len(questions))
        for question_check in questions:
            with self.subTest(question=question_check.question_number):
                self.assertTrue(question_check.figures.exists(), "question has no image in the review")
        from apps.questions.models import ExtractedQuestion
        # A numerical item needs a number, a single-choice item needs a letter.
        keys = {}
        for q in questions:
            if q.detected_type == ExtractedQuestion.DetectedType.NUMERICAL:
                keys[f"key_{q.pk}"] = "876.25"
            elif q.detected_type == ExtractedQuestion.DetectedType.MULTIPLE:
                keys[f"key_{q.pk}"] = "A,B"
            else:
                keys[f"key_{q.pk}"] = "A"
        keys.update({f"include_{q.pk}": "on" for q in questions})
        keys.update({"duration_minutes": "30", "total_marks": "100", "passing_percentage": "40"})
        # Every original image must load: the review is unusable if the page
        # renders without the source crops.
        figures = list(paper.figures.all())
        self.assertTrue(figures, "extraction saved no source images")
        sample = figures[:6]
        for figure in sample:
            with self.subTest(figure=figure.pk):
                self.assertEqual(client.get(reverse("founder:figure_file", args=[figure.pk])).status_code, 200)
        for question in questions[:3]:
            if question.private_image:
                with self.subTest(question=question.question_number):
                    self.assertEqual(
                        client.get(reverse("founder:extracted_image", args=[question.pk])).status_code, 200)

        publish = client.post(review_url, keys)
        self.assertEqual(publish.status_code, 302)
        exam = Exam.objects.get(title="Standalone chapter test")
        self.assertEqual(exam.creator, self.founder)
        self.assertTrue(exam.exam_questions.exists())


class CardSolutionsEntryTests(StudioTestCase):
    """Every card offers the solutions PDF, before and after publishing."""

    def make_paper(self, slot, *, total=2, with_solution=0):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.questions.models import ExtractedQuestion, QuestionPaperUpload

        paper = QuestionPaperUpload.objects.create(
            category=self.category, uploaded_by=self.founder, title="Studio source paper",
            is_classroom_private=True)
        for index in range(1, total + 1):
            question = ExtractedQuestion.objects.create(
                paper=paper, question_number=index, question_text=f"Staged question {index}")
            if index <= with_solution:
                question.solution_image.save(
                    f"cut-{index}.png",
                    SimpleUploadedFile("cut.png", b"\x89PNG\r\n\x1a\n", content_type="image/png"),
                    save=True)
        slot.source_paper = paper
        slot.save(update_fields=["source_paper"])
        return paper

    def test_a_published_card_without_solutions_offers_the_upload(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        paper = self.make_paper(slot, total=2, with_solution=0)
        client = self.unlocked()

        response = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add solutions")
        self.assertContains(response, "Not added")
        self.assertContains(response, "No step-by-step solutions yet.")
        self.assertContains(response, reverse("founder:paper_solutions", args=[paper.pk]))
        self.assertContains(response, "<th>Solutions</th>", html=True)

    def test_attached_solutions_are_counted_on_the_card(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        self.make_paper(slot, total=2, with_solution=2)
        client = self.unlocked()

        response = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertContains(response, "2 ready")
        self.assertNotContains(response, "No step-by-step solutions yet.")
        self.assertContains(response, ">Solutions</a>", html=False)

    def test_a_draft_card_can_upload_solutions_before_it_is_published(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        paper = self.make_paper(slot, total=1, with_solution=0)
        client = self.unlocked()

        response = client.get(reverse("founder:admin_series_detail", args=[series.pk]))
        self.assertContains(response, "Add solutions")
        self.assertContains(response, reverse("founder:paper_solutions", args=[paper.pk]))
        # The page itself is reachable from the dashboard for a draft card.
        page = client.get(reverse("founder:paper_solutions", args=[paper.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Upload the solutions PDF")

    def test_the_preview_and_source_pages_link_to_the_solutions_upload(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot)
        paper = self.make_paper(slot, total=1, with_solution=0)
        client = self.unlocked()
        solutions_url = reverse("founder:paper_solutions", args=[paper.pk])

        preview = client.get(reverse("founder:admin_slot_preview", args=[series.pk, slot.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, solutions_url)

        source = client.get(reverse("founder:paper_review", args=[paper.pk]))
        self.assertEqual(source.status_code, 200)
        self.assertContains(source, solutions_url)


class SlotUploadResilienceTests(StudioTestCase):
    """The upload page must survive a broken side panel.

    The founder reached /founder/admin/series/<n>/slot/<n>/upload/ and got a 500,
    which blocks every series from ever being filled. The upload form is the
    door to the whole workflow, so the optional panels (paid buyers, reviewed
    tests to attach) may fail on real data without taking the page down.
    """

    def url(self, series, slot):
        return reverse("founder:admin_slot_pdf_upload",
                       kwargs={"series_pk": series.pk, "slot_pk": slot.pk})

    def test_the_upload_page_renders_even_when_the_panels_explode(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        client = self.unlocked()
        with patch("apps.core.founder_studio._series_paid_buyers", side_effect=RuntimeError("boom")), \
                patch("apps.core.founder_studio.eligible_attach_exams", side_effect=RuntimeError("boom")):
            response = client.get(self.url(series, slot))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload PDF")

    def test_a_reviewed_paper_with_unreadable_assets_is_not_offered(self):
        from apps.core.founder_studio import eligible_attach_exams
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        self.make_ready_exam(slot, attach=False)
        with patch("apps.exams.series.series_content_is_private",
                   side_effect=RuntimeError("private storage is unreadable")):
            self.assertEqual(eligible_attach_exams(self.founder, series), [])

    def test_the_upload_page_still_offers_the_form_for_a_fresh_card(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        response = self.unlocked().get(self.url(series, slot))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "pdf_file")


class SlotUploadBackgroundExtractionTests(StudioTestCase):
    """Extraction must never run inside the upload request.

    A 100-page paper took longer than gunicorn's 60 second timeout, the worker
    was killed, and the founder got "Internal Server Error" while the PDF was
    saved. The POST now queues the work and answers immediately.
    """

    def post(self, series, slot):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.questions.test_jee_main_workflow import jee_style_pdf

        return self.unlocked().post(
            reverse("founder:admin_slot_pdf_upload", args=[series.pk, slot.pk]), {
                "title": "Queued paper", "subject": "Physics", "target_type": "jee_main",
                "image_first": "on",
                "pdf_file": SimpleUploadedFile("queued.pdf", jee_style_pdf(),
                                               content_type="application/pdf"),
            })

    def test_the_upload_queues_extraction_instead_of_blocking_the_request(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        with patch("apps.questions.tasks.extract_founder_series_paper.delay") as delay:
            response = self.post(series, slot)
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertIsNotNone(slot.source_paper_id)
        delay.assert_called_once_with(slot.source_paper_id)
        self.assertEqual(slot.source_paper.extracted_questions.count(), 0)

    def test_a_missing_broker_falls_back_to_extracting_right_away(self):
        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        with patch("apps.questions.tasks.extract_founder_series_paper.delay",
                   side_effect=RuntimeError("broker down")):
            response = self.post(series, slot)
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertGreater(slot.source_paper.extracted_questions.count(), 0)

    def test_the_review_page_says_extraction_is_running(self):
        from apps.questions.models import QuestionPaperUpload

        series = self.make_series(tests=2)
        slot = series.slots.get(position=1)
        with patch("apps.questions.tasks.extract_founder_series_paper.delay"):
            self.post(series, slot)
        slot.refresh_from_db()
        QuestionPaperUpload.objects.filter(pk=slot.source_paper_id).update(status="processing")
        page = self.unlocked().get(reverse("founder:admin_slot_review",
                                           args=[series.pk, slot.pk, slot.source_paper_id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Extraction is running")
