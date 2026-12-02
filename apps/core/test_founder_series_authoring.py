"""Founder-to-student series workflows on synthetic PDFs and sandbox payments."""
import hashlib
import hmac
import json
import os
import tempfile
from decimal import Decimal
from itertools import count
from unittest.mock import MagicMock, patch

import fitz
import pyotp
import razorpay
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret
from apps.core.models import FounderAccess
from apps.exams.models import (Category, Exam, ExamAttempt, ExamQuestion, ExamResponse, SeriesSlot,
                               TestSeries)
from apps.exams.series import series_on_sale, series_start_allowed
from apps.payments import pack_gateway
from apps.payments.models import CreditGrant, CreditUse, PackCheckout, PackPayment, PackRefund
from apps.payments.packs import has_series_access
from apps.payments.test_helpers import sandbox_grant
from apps.questions.models import Question, QuestionOption, QuestionPaperUpload
from apps.questions.test_jee_main_workflow import jee_style_pdf

KEY = Fernet.generate_key().decode()
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticFounderSeriesPassword987!"


@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FounderSeriesAuthoringTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="founder-series-")
        self.addCleanup(self.root.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=os.path.join(self.root.name, "public"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private")))
        self.owner = User.objects.create_superuser("series-founder", "founder-series@example.test", PASSWORD)
        self.student = User.objects.create_user("series-learner", "learner-series@example.test", PASSWORD,
                                                role="STUDENT", exam_track="jee")
        self.neet = User.objects.create_user("neet-learner", "neet-series@example.test", PASSWORD,
                                             role="STUDENT", exam_track="neet")
        FounderAccess.objects.create(user=self.owner, is_enabled=True, encrypted_totp_secret=encrypt_secret(SECRET))
        self.founder = Client()
        self.founder.force_login(self.owner)
        result = self.founder.post(reverse("founder:verify"), {"password": PASSWORD, "code": pyotp.TOTP(SECRET).now()})
        self.assertEqual(result.status_code, 302)
        self.candidate = Client()
        self.candidate.force_login(self.student)

    def create_series(self, title="JEE chapter practice", count=2, price="0", free=1, mode="incremental"):
        response = self.founder.post(reverse("founder:series_create"), {
            "title": title, "track": "jee", "subject": "Physics", "description": "Chapter practice",
            "expected_tests": count, "price": price, "free_test_count": free, "release_mode": mode,
        })
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        return TestSeries.objects.get(title=title)

    def upload(self, series, position=1):
        slot = series.slots.get(position=position)
        response = self.founder.post(reverse("founder:series_upload", args=[series.pk, slot.pk]), {
            "title": f"Chapter paper {position}", "subject": "Physics", "target_type": "jee_main", "image_first": "on",
            "pdf_file": SimpleUploadedFile(f"source-{position}.pdf", jee_style_pdf(), content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        slot.refresh_from_db()
        self.assertIsNotNone(slot.source_paper_id)
        return slot

    def publish_test(self, slot):
        response = self.founder.post(reverse("founder:paper_review", args=[slot.source_paper_id]), {
            "duration_minutes": 25, "answer_key_text": "1:A, 2:876.25, 3:-2.5, 4:0, 5:B",
            "confirm_review": "on", "acknowledge_images": "on", "acknowledge_review": "on",
            "acknowledge_unassigned": "on",
        })
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        slot.refresh_from_db()
        self.assertIsNotNone(slot.exam_id)
        return slot.exam

    @staticmethod
    def solutions_pdf(blocks):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            y = 60
            for number, text in blocks:
                page.insert_text((40, y), f"{number}. {text}", fontsize=10)
                y += 26
            return doc.write()

    def test_a_separate_solutions_pdf_is_cut_into_the_published_snapshot(self):
        series = self.create_series(count=2, price="299.00", free=1)
        slot = self.upload(series, position=2)
        paper = slot.source_paper
        staged = list(paper.extracted_questions.order_by("question_number", "id"))
        self.assertTrue(staged)

        data = self.solutions_pdf([(q.question_number, f"Worked solution for question {q.question_number}.")
                                   for q in staged])
        response = self.founder.post(
            reverse("founder:paper_solutions", args=[paper.pk]),
            {"solutions_pdf": SimpleUploadedFile("solutions.pdf", data, content_type="application/pdf")})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Worked solution for question 1")
        record = paper.solution_uploads.get()
        self.assertEqual(record.matched, len(staged))
        self.assertTrue(record.segments)

        # The founder previews the exact cut before anything is applied.
        crop = self.founder.get(reverse("founder:paper_solution_crop",
                                        args=[paper.pk, staged[0].question_number]))
        self.assertEqual(crop.status_code, 200)
        self.assertEqual(crop["Content-Type"], "image/png")
        self.assertTrue(crop.content.startswith(b"\x89PNG"))

        response = self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]), {})
        self.assertEqual(response.status_code, 302)
        for question in staged:
            question.refresh_from_db()
            self.assertTrue(question.solution_image, f"Q{question.question_number} has no solution cut")
            self.assertEqual(question.explanation, "")

        exam = self.publish_test(slot)
        snapshots = list(exam.exam_questions.select_related("question").order_by("order"))
        self.assertTrue(snapshots)
        self.assertTrue(all(item.question.solution_image for item in snapshots))

        # A caption is optional and is shown under the cut.
        first = staged[0]
        self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]),
                          {"overwrite": "yes", f"solution_{first.pk}": "Always subtract the zero error."})
        first.refresh_from_db()
        self.assertEqual(first.explanation, "Always subtract the zero error.")

    def test_an_already_published_test_can_receive_solution_cuts(self):
        series = self.create_series(count=2, price="299.00", free=1)
        slot = self.upload(series, position=2)
        paper = slot.source_paper
        # Simulate the old, wrong state: a published test holding a mangled
        # text transcription and no picture.
        for question in paper.extracted_questions.all():
            question.explanation = f"mangled transcription {question.question_number}"
            question.save(update_fields=["explanation"])
        exam = self.publish_test(slot)
        self.assertTrue(exam.exam_questions.exists())
        self.assertFalse(exam.questions.exclude(solution_image="").exists())
        self.assertTrue(exam.questions.exclude(explanation="").exists())
        # A typed question keeps a grading-time copy of the text; the update has
        # to reach that copy too, or the wrong text stays on screen.
        reader = User.objects.create_user("stale_snapshot_reader", email="stale@example.test",
                                          role="STUDENT", exam_track="jee")
        typed_question = exam.questions.filter(question_type="numerical").first()
        self.assertIsNotNone(typed_question)
        attempt = ExamAttempt.objects.create(exam=exam, student=reader,
                                             status=ExamAttempt.AttemptStatus.SUBMITTED)
        ExamResponse.objects.create(
            attempt=attempt, order=1,
            exam_question=exam.exam_questions.get(question=typed_question),
            typed_grading_snapshot={"explanation": "mangled transcription", "key": "5"})

        staged = list(paper.extracted_questions.order_by("question_number", "id"))
        data = self.solutions_pdf([(q.question_number, f"Solution {q.question_number}.") for q in staged])
        self.founder.post(reverse("founder:paper_solutions", args=[paper.pk]),
                          {"solutions_pdf": SimpleUploadedFile("solutions.pdf", data, content_type="application/pdf")})
        response = self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]),
                                     {"update_live": "yes", "overwrite": "yes"})
        self.assertEqual(response.status_code, 302)

        live = list(exam.questions.all())
        self.assertTrue(live)
        self.assertTrue(all(question.solution_image for question in live))
        # With "replace" chosen and an empty caption, the wrong text is removed
        # instead of sitting under the correct picture — in the snapshot and in
        # the grading-time copy the student's result page reads.
        self.assertFalse(exam.questions.exclude(explanation="").exists())
        attempt.responses.first().refresh_from_db()
        self.assertEqual(attempt.responses.first().typed_grading_snapshot["explanation"], "")
        # Questions, keys and marks of the published snapshot are untouched.
        self.assertEqual(exam.exam_questions.count(), len(staged))

    def test_a_student_can_read_only_their_own_solution_cut(self):
        series = self.create_series(count=2, price="299.00", free=1)
        slot = self.upload(series, position=2)
        paper = slot.source_paper
        staged = list(paper.extracted_questions.order_by("question_number", "id"))
        data = self.solutions_pdf([(q.question_number, f"Solution {q.question_number}.") for q in staged])
        self.founder.post(reverse("founder:paper_solutions", args=[paper.pk]),
                          {"solutions_pdf": SimpleUploadedFile("solutions.pdf", data, content_type="application/pdf")})
        self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]), {})
        exam = self.publish_test(slot)
        exam_question = exam.exam_questions.select_related("question").order_by("order").first()
        student = User.objects.create_user("series_solution_reader", email="reader@example.test",
                                           role="STUDENT", exam_track="jee")
        stranger = User.objects.create_user("series_solution_stranger", email="stranger@example.test",
                                            role="STUDENT", exam_track="jee")
        attempt = ExamAttempt.objects.create(exam=exam, student=student,
                                             status=ExamAttempt.AttemptStatus.SUBMITTED)
        ExamResponse.objects.create(attempt=attempt, exam_question=exam_question, order=1)
        url = reverse("exams:series_attempt_solution", args=[attempt.attempt_uuid, exam_question.question_id])
        self.student_client = self.client_class()
        self.student_client.force_login(student)
        response = self.student_client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        other = self.client_class()
        other.force_login(stranger)
        self.assertEqual(other.get(url).status_code, 404)

        # Solutions are part of the released review, exactly like the answer key.
        exam.allow_review_answers = True
        exam.save(update_fields=["allow_review_answers"])
        review = self.student_client.get(reverse("exams:student_result_review", args=[attempt.attempt_uuid]))
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, url)
        self.assertNotContains(review, "No confirmed explanation is available")

    def test_solutions_apply_never_overwrites_without_permission(self):
        series = self.create_series(count=2, price="299.00", free=1)
        slot = self.upload(series, position=2)
        paper = slot.source_paper
        first = paper.extracted_questions.order_by("question_number", "id").first()
        first.explanation = "Hand-written explanation."
        first.save(update_fields=["explanation"])
        self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]),
                          {f"solution_{first.pk}": "Replacement text."})
        first.refresh_from_db()
        self.assertEqual(first.explanation, "Hand-written explanation.")
        self.founder.post(reverse("founder:paper_solutions_apply", args=[paper.pk]),
                          {"overwrite": "yes", f"solution_{first.pk}": "Replacement text."})
        first.refresh_from_db()
        self.assertEqual(first.explanation, "Replacement text.")

    def test_catalog_draft_pdf_review_publication_and_student_start(self):
        series = self.create_series(count=2)
        another = self.create_series("JEE mechanics", count=21, price="50.00", free=0)
        self.assertEqual(another.slots.count(), 21)  # no fixed 16-test limit
        self.assertFalse(series.is_active)
        slot = self.upload(series)
        paper = slot.source_paper
        self.assertTrue(paper.private_pdf_file)
        self.assertFalse(paper.pdf_file)
        self.assertEqual(paper.extracted_questions.count(), 5)
        self.assertContains(self.founder.get(reverse("founder:paper_review", args=[paper.pk])), "Review Chapter paper 1")
        question = paper.extracted_questions.get(question_number=1)
        self.assertContains(self.founder.get(reverse("founder:question_edit", args=[question.pk])), "Edit question 1")
        self.assertContains(self.founder.get(reverse("founder:figures", args=[question.pk])), "Manage images")
        self.assertEqual(self.candidate.get(reverse("founder:paper_pdf", args=[paper.pk])).status_code, 403)
        exam = self.publish_test(slot)
        self.assertFalse(CreditUse.objects.filter(user=self.owner).exists())
        self.assertNotContains(self.candidate.get(reverse("exams:series")), series.title)
        response = self.founder.post(reverse("founder:series_visibility", args=[series.pk]), {"action": "publish"})
        self.assertEqual(response.status_code, 302)
        series.refresh_from_db()
        self.assertTrue(series.is_active)
        catalog = self.candidate.get(reverse("exams:series"))
        self.assertContains(catalog, series.title)
        self.assertNotContains(catalog, exam.title)
        self.assertNotContains(catalog, another.title)  # draft
        detail = self.candidate.get(reverse("exams:series_detail", args=[series.pk]))
        self.assertContains(detail, exam.title)
        self.assertContains(detail, "Not published yet")
        self.assertFalse(ExamAttempt.objects.filter(student=self.student).exists())
        self.assertContains(self.candidate.get(reverse("exams:exam_instructions", args=[exam.slug])), "Start")
        self.candidate.post(reverse("exams:exam_start", args=[exam.slug]))
        attempt = exam.attempts.get(student=self.student)
        self.assertEqual(attempt.status, "in_progress")
        self.assertFalse(CreditUse.objects.filter(user=self.student, kind="classroom").exists())
        # A repeated publish cannot replace the immutable test or restart its timer.
        previous = attempt.expires_at
        self.founder.post(reverse("founder:paper_review", args=[paper.pk]), {})
        slot.refresh_from_db(); attempt.refresh_from_db()
        self.assertEqual((slot.exam_id, attempt.expires_at), (exam.pk, previous))
        self.founder.post(reverse("founder:series_visibility", args=[series.pk]), {"action": "archive"})
        series.refresh_from_db(); self.assertTrue(series.is_active)  # an attempt protects access
        self.candidate.force_login(self.neet)
        self.assertEqual(self.candidate.get(reverse("exams:series_detail", args=[series.pk])).status_code, 404)

    def test_together_policy_requires_all_reviewed_tests(self):
        series = self.create_series(title="Complete JEE mock", count=2, mode="together")
        self.publish_test(self.upload(series, 1))
        self.founder.post(reverse("founder:series_visibility", args=[series.pk]), {"action": "publish"})
        series.refresh_from_db(); self.assertFalse(series.is_active)
        self.publish_test(self.upload(series, 2))
        self.founder.post(reverse("founder:series_visibility", args=[series.pk]), {"action": "publish"})
        series.refresh_from_db(); self.assertTrue(series.is_active)
        # Adding slots to an already-public all-at-once series requires an
        # explicit switch to incremental release; existing availability stays.
        response = self.founder.post(reverse("founder:series_edit", args=[series.pk]), {
            "title": series.title, "subject": "Physics", "description": "", "expected_tests": 3,
            "price": "0", "free_test_count": 1, "release_mode": "together"})
        self.assertContains(response, "switch to individual release")
        series.refresh_from_db(); self.assertEqual(series.expected_tests, 2)

    def test_reorder_draft_papers_preserves_review_and_rejects_published_slots(self):
        series = self.create_series(count=3)
        first = self.upload(series, 1)
        second = self.upload(series, 2)
        paper_one, paper_two = first.source_paper_id, second.source_paper_id
        question = first.source_paper.extracted_questions.first()
        question.question_text = "Human-corrected synthetic question"
        question.save(update_fields=["question_text"])
        # Move to an empty position, then swap two staged papers.
        self.founder.post(reverse("founder:series_reorder", args=[series.pk, first.pk]), {"position": 3})
        first.refresh_from_db(); third = series.slots.get(position=3)
        self.assertIsNone(first.source_paper_id)
        self.assertEqual(third.source_paper_id, paper_one)
        self.founder.post(reverse("founder:series_reorder", args=[series.pk, third.pk]), {"position": 2})
        third.refresh_from_db(); second.refresh_from_db(); question.refresh_from_db()
        self.assertEqual((second.source_paper_id, third.source_paper_id), (paper_one, paper_two))
        self.assertEqual(question.question_text, "Human-corrected synthetic question")
        exam = self.publish_test(second)
        denied = self.founder.post(reverse("founder:series_reorder", args=[series.pk, third.pk]),
                                   {"position": 2}, follow=True)
        self.assertContains(denied, "Published tests cannot be reordered")
        second.refresh_from_db(); third.refresh_from_db()
        self.assertEqual((second.exam_id, second.source_paper_id, third.source_paper_id),
                         (exam.pk, paper_one, paper_two))

    def test_legacy_publisher_cannot_claim_founder_staged_slot_or_release_its_keys(self):
        original = TestSeries.objects.get(legacy_product="series_jee")
        reserved = self.upload(original, 1)
        staged_id = reserved.source_paper_id
        response = self.founder.post(reverse("questions:classroom_paper_upload"), {
            "title": "Separate legacy paper", "subject": "Physics", "target_type": "jee_main", "image_first": "on",
            "pdf_file": SimpleUploadedFile("legacy.pdf", jee_style_pdf(), content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        legacy_paper = QuestionPaperUpload.objects.get(title="Separate legacy paper")
        data = {"position": 1, "duration_minutes": 25, "answer_key_text": "1:A, 2:876.25, 3:-2.5, 4:0, 5:B",
                "confirm_review": "on", "acknowledge_images": "on", "acknowledge_review": "on",
                "acknowledge_unassigned": "on"}
        response = self.founder.post(reverse("questions:series_paper_publish", args=[legacy_paper.pk]), data)
        self.assertContains(response, "Choose an empty slot without a staged PDF")
        reserved.refresh_from_db()
        self.assertEqual((reserved.source_paper_id, reserved.exam_id), (staged_id, None))
        # The old route remains useful for its own empty legacy slots.
        data["position"] = 2
        response = self.founder.post(reverse("questions:series_paper_publish", args=[legacy_paper.pk]), data)
        self.assertRedirects(response, reverse("exams:series_operator"), fetch_redirect_response=False)
        self.assertIsNotNone(original.slots.get(position=2).exam_id)
        exam = self.publish_test(reserved)
        self.assertFalse(exam.allow_review_answers)
        self.assertEqual(self.founder.post(reverse("exams:series_release_keys", args=[reserved.pk])).status_code, 404)
        exam.refresh_from_db(); self.assertFalse(exam.allow_review_answers)
        self.founder.post(reverse("founder:series_release_keys", args=[reserved.pk]))
        exam.refresh_from_db(); self.assertTrue(exam.allow_review_answers)

    def test_founder_step_up_and_other_people_pdfs_are_not_bypassed(self):
        series = self.create_series()
        slot = self.upload(series)
        paper = slot.source_paper
        student_private = QuestionPaperUpload.objects.create(title="Student secret", uploaded_by=self.student,
            category=paper.category, is_student_private=True, target_type="jee")
        self.assertEqual(self.founder.get(reverse("founder:paper_review", args=[student_private.pk])).status_code, 404)
        # The old classroom routes cannot bypass founder step-up for a source
        # uploaded from this workspace, even when the same account owns it.
        question = paper.extracted_questions.first()
        for name, obj_id in (("classroom_paper_review", paper.pk), ("classroom_paper_pdf", paper.pk),
                             ("series_paper_publish", paper.pk), ("classroom_question_edit", question.pk),
                             ("classroom_figures", question.pk), ("classroom_figure_pool", paper.pk)):
            url = reverse(f"questions:{name}", args=[obj_id])
            self.assertEqual(self.founder.get(url).status_code, 404)
            self.assertIn(self.founder.post(url, {}).status_code, (404, 405))  # PDF is GET-only
        figure = paper.figures.first()
        self.assertIsNotNone(figure)
        self.assertEqual(self.founder.get(reverse("questions:classroom_figure_file", args=[figure.pk])).status_code, 404)
        self.assertEqual(self.founder.post(reverse("questions:classroom_answer_image_preview", args=[paper.pk]), {}).status_code, 404)
        self.assertNotContains(self.founder.get(reverse("exams:classroom_hub")), paper.title)
        private = self.founder.get(reverse("founder:paper_review", args=[paper.pk]))
        self.assertIn("no-store", private["Cache-Control"])
        self.assertIn("script-src 'self'", private["Content-Security-Policy"])
        self.assertEqual(self.candidate.post(reverse("founder:series_create"), {}).status_code, 403)
        self.founder.post(reverse("founder:lock"))
        self.assertRedirects(self.founder.get(reverse("founder:paper_review", args=[paper.pk])), reverse("founder:verify"), fetch_redirect_response=False)
        before = TestSeries.objects.count()
        self.founder.post(reverse("founder:series_create"), {
            "title": "not created", "track": "jee", "expected_tests": 1, "price": "0", "free_test_count": 0,
            "release_mode": "incremental"})
        self.assertEqual(TestSeries.objects.count(), before)


@override_settings(ALLOW_TEST_PAYMENT_CREDITS=True, RAZORPAY_KEY_ID="rzp_test_Unit123",
                   RAZORPAY_KEY_SECRET="synthetic", RAZORPAY_WEBHOOK_SECRET="synthetic_webhook",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SeriesScopedPaymentTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user("series-payer", "series-payer@example.test", role="STUDENT", exam_track="jee")
        self.author = User.objects.create_user("series-author", "series-author@example.test", role="ADMIN")
        self.category = Category.objects.create(name="Series payment fixtures", slug="series-payment-fixtures")
        self.client.force_login(self.student)
        self.api = razorpay.Client(auth=("rzp_test_Unit123", "synthetic"))
        orders = count(1)
        self.api.order.create = MagicMock(side_effect=lambda data, **kw: {
            "id": f"order_SeriesPayment{next(orders)}", "amount": data["amount"], "currency": data["currency"]})
        patcher = patch("apps.payments.gateway.client", return_value=self.api)
        patcher.start(); self.addCleanup(patcher.stop)

    def make_series(self, name):
        return TestSeries.objects.create(title=name, track="jee", expected_tests=2, free_test_count=0,
            price_paise=9900, release_mode="incremental", is_active=True)

    def add_test(self, series, position):
        exam = Exam.objects.create(title=f"{series.title} test {position}", slug=f"series-payment-{series.pk}-{position}",
            creator=self.author, category=self.category, status="published", target_type="jee_main", duration_minutes=20)
        question = Question.objects.create(category=self.category, creator=self.author, target_type="jee_main",
            is_classroom_snapshot=True, subject="Physics", question_text="Synthetic question", answer_status="manually_verified")
        QuestionOption.objects.create(question=question, option_key="A", option_text="Yes", is_correct=True)
        QuestionOption.objects.create(question=question, option_key="B", option_text="No", is_correct=False)
        ExamQuestion.objects.create(exam=exam, question=question, order=1, positive_marks=4, negative_marks=1)
        SeriesSlot.objects.create(series=series, position=position, exam=exam)
        return exam

    def webhook(self, event, event_id, *, secret="synthetic_webhook"):
        body = json.dumps(event, separators=(",", ":"))
        signature = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        return self.client.post(reverse("payments:webhook"), body, content_type="application/json",
                                HTTP_X_RAZORPAY_SIGNATURE=signature, HTTP_X_RAZORPAY_EVENT_ID=event_id)

    def create_order(self, series):
        response = self.client.post(reverse("payments:series_start", args=[series.pk]),
                                    {"accept_terms": "yes", "expected_price_paise": str(series.price_paise)})
        self.assertEqual(response.status_code, 302)
        return PackCheckout.objects.get(series=series, user=self.student)

    @staticmethod
    def capture(checkout, payment_id):
        return {"id": payment_id, "order_id": checkout.provider_order_id, "status": "captured", "captured": True,
                "amount": checkout.amount_paise, "currency": checkout.currency}

    def test_per_series_capture_price_snapshot_future_tests_and_refund_isolation(self):
        first = self.make_series("JEE Physics chapters")
        second = self.make_series("JEE Maths chapters")
        first_exam = self.add_test(first, 1)
        second_exam = self.add_test(second, 1)
        self.assertTrue(series_on_sale(first))
        original = TestSeries.objects.get(legacy_product="series_jee")
        sandbox_grant(self.student, "series_jee")
        self.assertTrue(has_series_access(self.student, original))
        self.assertFalse(has_series_access(self.student, first))
        self.assertFalse(has_series_access(self.student, second))
        start = reverse("payments:series_start", args=[first.pk])
        self.client.post(start, {"accept_terms": "yes", "expected_price_paise": "9800"})
        self.assertFalse(PackCheckout.objects.filter(series=first).exists())
        self.client.post(start, {"accept_terms": "yes", "expected_price_paise": "9900"})
        checkout = PackCheckout.objects.get(series=first)
        self.assertEqual((checkout.product, checkout.amount_paise, checkout.units), ("series", 9900, 1))
        first.price_paise = 14900
        first.save(update_fields=["price_paise"])
        stale_order = self.client.post(start, {"accept_terms": "yes", "expected_price_paise": "14900"}, follow=True)
        self.assertContains(stale_order, "earlier pending checkout retains its original price")
        self.assertEqual(PackCheckout.objects.filter(series=first).count(), 1)
        self.assertContains(self.client.get(reverse("payments:pack_checkout", args=[checkout.reference])), "99.00")
        payment = {"id": "pay_SeriesPayment", "order_id": checkout.provider_order_id, "status": "captured",
                   "amount": 9900, "currency": "INR"}
        pack_gateway.activate_capture(checkout.pk, payment)
        self.assertTrue(has_series_access(self.student, first))
        self.assertFalse(has_series_access(self.student, second))
        self.assertTrue(series_start_allowed(self.student, first_exam))
        self.assertFalse(series_start_allowed(self.student, second_exam))
        future = self.add_test(first, 2)
        self.assertTrue(series_start_allowed(self.student, future))
        grant = CreditGrant.objects.get(checkout=checkout)
        grant.is_revoked = True; grant.save(update_fields=["is_revoked"])
        self.assertFalse(has_series_access(self.student, first))
        self.assertTrue(has_series_access(self.student, original))

    def test_signed_refund_webhooks_are_idempotent_and_do_not_touch_other_series_or_attempts(self):
        first = self.make_series("Webhook physics")
        second = self.make_series("Webhook maths")
        first_exam = self.add_test(first, 1)
        self.add_test(second, 1)
        original = TestSeries.objects.get(legacy_product="series_jee")
        sandbox_grant(self.student, "series_jee")
        first_checkout, second_checkout = self.create_order(first), self.create_order(second)
        first_payment = self.capture(first_checkout, "pay_SeriesRefund1")
        second_payment = self.capture(second_checkout, "pay_SeriesRefund2")
        capture_one = {"event": "payment.captured", "payload": {"payment": {"entity": first_payment}}}
        capture_two = {"event": "payment.captured", "payload": {"payment": {"entity": second_payment}}}
        self.assertEqual(self.webhook(capture_one, "bad-signature", secret="incorrect").status_code, 400)
        self.assertFalse(has_series_access(self.student, first))
        for event, key in ((capture_one, "first-capture"), (capture_one, "first-capture"),
                           (capture_one, "first-capture-again"), (capture_two, "second-capture")):
            self.assertEqual(self.webhook(event, key).status_code, 200)
        self.assertEqual(CreditGrant.objects.filter(checkout=first_checkout).count(), 1)
        self.assertTrue(has_series_access(self.student, first))
        self.assertTrue(has_series_access(self.student, second))
        self.assertTrue(has_series_access(self.student, original))
        self.client.post(reverse("exams:exam_start", args=[first_exam.slug]))
        attempt = first_exam.attempts.get(student=self.student)
        deadline = attempt.expires_at
        partial = {"event": "refund.processed", "payload": {"refund": {"entity": {
            "id": "rfnd_SeriesPartial", "payment_id": first_payment["id"], "amount": 1000,
            "currency": "INR", "status": "processed"}}}}
        self.assertEqual(self.webhook(partial, "partial-series").status_code, 200)
        self.assertEqual(self.webhook(partial, "partial-series-again").status_code, 200)
        self.assertFalse(has_series_access(self.student, first))
        self.assertTrue(has_series_access(self.student, second))
        self.assertTrue(has_series_access(self.student, original))
        self.assertEqual(self.client.get(reverse("exams:exam_session", args=[attempt.attempt_uuid])).status_code, 200)
        self.client.post(reverse("exams:exam_start", args=[first_exam.slug]))  # resume, never reset
        attempt.refresh_from_db(); self.assertEqual(attempt.expires_at, deadline)
        attempt.submit_attempt()
        self.assertEqual(self.client.get(reverse("exams:exam_completed", args=[attempt.attempt_uuid])).status_code, 200)
        full = {"event": "refund.processed", "payload": {"refund": {"entity": {
            "id": "rfnd_SeriesRemaining", "payment_id": first_payment["id"], "amount": 8900,
            "currency": "INR", "status": "processed"}}}}
        self.assertEqual(self.webhook(full, "full-series").status_code, 200)
        self.assertEqual(self.webhook(capture_one, "old-capture-after-refund").status_code, 200)
        first_checkout.refresh_from_db()
        self.assertEqual(first_checkout.status, "refunded")
        self.assertEqual(PackRefund.objects.filter(payment__checkout=first_checkout).count(), 2)
        self.assertEqual(PackPayment.objects.filter(checkout=first_checkout).count(), 1)
        self.assertFalse(has_series_access(self.student, first))
        self.assertTrue(has_series_access(self.student, second))
        self.assertTrue(ExamAttempt.objects.filter(pk=attempt.pk).exists())

    def test_refund_before_capture_never_temporarily_unlocks_series(self):
        series = self.make_series("Early refunded series")
        self.add_test(series, 1)
        checkout = self.create_order(series)
        capture = self.capture(checkout, "pay_SeriesEarly")
        refunded = {**capture, "status": "refunded", "amount_refunded": 9900, "refund_status": "full"}
        event = {"event": "refund.processed", "payload": {"payment": {"entity": refunded}, "refund": {"entity": {
            "id": "rfnd_SeriesEarly", "payment_id": capture["id"], "amount": 9900,
            "currency": "INR", "status": "processed"}}}}
        self.assertEqual(self.webhook(event, "early-series-refund").status_code, 200)
        self.assertEqual(self.webhook(event, "early-series-refund-again").status_code, 200)
        self.assertFalse(has_series_access(self.student, series))
        self.assertTrue(CreditGrant.objects.get(checkout=checkout).is_revoked)
        old_capture = {"event": "payment.captured", "payload": {"payment": {"entity": capture}}}
        self.assertEqual(self.webhook(old_capture, "late-series-capture").status_code, 200)
        self.assertFalse(has_series_access(self.student, series))
        self.assertEqual(PackRefund.objects.filter(payment__checkout=checkout).count(), 1)
