"""The sale report must name the real reason a paid series is not sellable."""
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.accounts.models import User
from apps.exams.models import Category, Exam, ExamQuestion, SeriesSlot, TestSeries
from apps.exams.series import series_on_sale
from apps.exams.series_diagnostics import explain_series, slot_blockers
from apps.questions.models import AnswerStatus, Question, QuestionOption


class SeriesSaleDiagnosticsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("diag-founder", email="diag@example.test", role="TEACHER")
        self.category = Category.objects.create(name="Diagnostics", slug="diagnostics")
        self.series = TestSeries.objects.create(
            track="jee", title="JEE diagnostics series", expected_tests=3,
            free_test_count=1, price_paise=29900, release_mode=TestSeries.ReleaseMode.INCREMENTAL)
        for position in (1, 2, 3):
            SeriesSlot.objects.create(series=self.series, position=position)

    def exam(self, slot_position=2, *, snapshot=False, verified=True):
        exam = Exam.objects.create(title=f"Paper {slot_position}", slug=f"paper-{slot_position}",
                                   category=self.category, creator=self.owner,
                                   status=Exam.ExamStatus.PUBLISHED, target_type="jee_main",
                                   duration_minutes=180)
        question = Question.objects.create(question_text="A body moves with constant velocity.",
                                           category=self.category, creator=self.owner,
                                           question_type=Question.QuestionType.MCQ_SINGLE,
                                           target_type="jee_main", is_classroom_snapshot=snapshot,
                                           answer_status=AnswerStatus.MANUALLY_VERIFIED if verified
                                           else AnswerStatus.NEEDS_REVIEW)
        QuestionOption.objects.create(question=question, option_key="A", option_text="4 m/s", is_correct=True, order=1)
        QuestionOption.objects.create(question=question, option_key="B", option_text="2 m/s", is_correct=False, order=2)
        ExamQuestion.objects.create(exam=exam, question=question)
        SeriesSlot.objects.filter(series=self.series, position=slot_position).update(exam=exam)
        return exam

    def test_an_ordinary_bank_paper_names_the_private_snapshot_rule(self):
        self.exam()
        problems = slot_blockers(self.series.slots.get(position=2))
        self.assertTrue(any("ordinary question-bank copies" in item for item in problems), problems)
        self.assertFalse(series_on_sale(self.series))

    def test_unverified_keys_are_named_once_the_content_is_private(self):
        self.exam(snapshot=True, verified=False)
        problems = slot_blockers(self.series.slots.get(position=2))
        self.assertTrue(any("answer keys are not marked as manually verified" in item for item in problems), problems)

    def test_a_private_keyed_paper_puts_the_series_on_sale(self):
        self.exam(snapshot=True)
        self.assertTrue(series_on_sale(self.series))
        out = StringIO()
        call_command("series_sale_status", "--id", str(self.series.pk), stdout=out)
        body = out.getvalue()
        self.assertIn("ON SALE      : yes", body)
        self.assertNotIn("students cannot buy", body)

    def test_empty_paid_slots_and_draft_state_are_explained(self):
        blockers = explain_series(self.series)["blockers"]
        self.assertTrue(any("No paid test is ready yet" in item for item in blockers), blockers)
        self.series.is_active = False
        self.series.save(update_fields=["is_active"])
        blockers = explain_series(self.series)["blockers"]
        self.assertTrue(any("draft" in item for item in blockers), blockers)

    def test_all_at_once_series_requires_every_slot(self):
        self.series.release_mode = TestSeries.ReleaseMode.TOGETHER
        self.series.save(update_fields=["release_mode"])
        self.exam(snapshot=True)
        blockers = explain_series(self.series)["blockers"]
        self.assertTrue(any("every slot" in item for item in blockers), blockers)

    def test_the_command_output_names_the_offending_slot(self):
        self.exam()
        out = StringIO()
        call_command("series_sale_status", "--id", str(self.series.pk), stdout=out)
        body = out.getvalue()
        self.assertIn("JEE diagnostics series", body)
        self.assertIn("students cannot buy because", body)
        self.assertIn("slot  2 (paid) : blocked", body)
