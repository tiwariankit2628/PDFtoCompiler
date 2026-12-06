"""Re-running extraction over an already-staged paper.

Deploying a layout fix does not rewrite rows that were saved by an older engine:
their crops and question boundaries stay wrong forever. The founder can now ask
for a re-extraction, and the only thing that must never happen is losing review
work that cannot be recreated from the PDF.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.core.models import AuditLog
from apps.questions.models import AnswerStatus, ExtractedQuestion, QuestionPaperUpload


from .test_admin_series import StudioTestCase  # noqa: E402  (shared founder fixtures)


class ReextractPaperTests(StudioTestCase):
    def make_paper(self, questions=2, **overrides):
        series = overrides.pop("series", None) or self.make_series()
        slot = series.slots.order_by("position").first()
        paper = QuestionPaperUpload.objects.create(
            title="Mock Test 3", category=self.category, subject="Physics", target_type="jee_main",
            uploaded_by=self.founder, is_classroom_private=True, image_first=True,
            extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL,
            private_pdf_file=SimpleUploadedFile("paper.pdf", b"%PDF-1.4 test",
                                                content_type="application/pdf"),
            status=QuestionPaperUpload.ProcessingStatus.EXTRACTED,
            questions_found=questions, extractor_version="layout-2025-01-1",
            **overrides,
        )
        slot.source_paper = paper
        slot.save(update_fields=["source_paper"])
        for number in range(1, questions + 1):
            ExtractedQuestion.objects.create(paper=paper, question_number=number,
                                             question_text=f"Question {number}?", page_number=1)
        return series, slot, paper

    def review_url(self, slot, paper):
        return reverse("founder:admin_slot_review",
                       args=[slot.series_id, slot.pk, paper.pk])

    def test_unreviewed_rows_are_cleared_and_requeued(self):
        _, slot, paper = self.make_paper()
        client = self.unlocked()
        with patch("apps.questions.tasks.extract_founder_series_paper.delay") as delay:
            response = client.post(reverse("founder:paper_reextract", args=[paper.pk]),
                                   {"next": self.review_url(slot, paper)})
        self.assertEqual(response.status_code, 302)
        delay.assert_called_once_with(paper.pk)
        paper.refresh_from_db()
        self.assertEqual(paper.extracted_questions.count(), 0)
        self.assertEqual(paper.status, QuestionPaperUpload.ProcessingStatus.PENDING)
        self.assertEqual(paper.extractor_version, "")
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_PAPER_REEXTRACTED").exists())

    def test_saved_keys_are_never_thrown_away(self):
        _, slot, paper = self.make_paper(questions=3)
        kept = paper.extracted_questions.order_by("question_number").first()
        kept.correct_option = "B"
        kept.answer_status = AnswerStatus.MANUALLY_VERIFIED
        kept.save(update_fields=["correct_option", "answer_status"])
        client = self.unlocked()
        with patch("apps.questions.tasks.extract_founder_series_paper.delay") as delay:
            response = client.post(reverse("founder:paper_reextract", args=[paper.pk]),
                                   {"next": self.review_url(slot, paper)})
        self.assertEqual(response.status_code, 302)
        delay.assert_not_called()
        self.assertEqual(paper.extracted_questions.count(), 3)
        self.assertIn("review work", " ".join(str(message) for message in response.wsgi_request._messages))

    def test_published_test_cannot_be_reextracted(self):
        _, slot, paper = self.make_paper()
        self.make_ready_exam(slot)
        client = self.unlocked()
        with patch("apps.questions.tasks.extract_founder_series_paper.delay") as delay:
            response = client.post(reverse("founder:paper_reextract", args=[paper.pk]),
                                   {"next": self.review_url(slot, paper)})
        self.assertEqual(response.status_code, 302)
        delay.assert_not_called()
        self.assertEqual(paper.extracted_questions.count(), 2)

    def test_a_student_cannot_reextract_a_paper(self):
        _, slot, paper = self.make_paper()
        response = self.student_client().post(reverse("founder:paper_reextract", args=[paper.pk]))
        self.assertIn(response.status_code, (403, 404))
        self.assertEqual(paper.extracted_questions.count(), 2)

    @override_settings()
    def test_review_screen_offers_the_rerun_only_before_review(self):
        _, slot, paper = self.make_paper()
        client = self.unlocked()
        page = client.get(self.review_url(slot, paper))
        self.assertContains(page, "Re-extract this PDF")
        self.assertContains(page, "older engine")

        kept = paper.extracted_questions.order_by("question_number").first()
        kept.correct_option = "A"
        kept.answer_status = AnswerStatus.MANUALLY_VERIFIED
        kept.save(update_fields=["correct_option", "answer_status"])
        page = client.get(self.review_url(slot, paper))
        self.assertNotContains(page, "Re-extract this PDF")
