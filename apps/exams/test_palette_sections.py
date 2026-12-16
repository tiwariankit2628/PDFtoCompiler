"""Subject blocks in the question palette: Physics, Chemistry, Biology.

A 180-question paper is printed in three subjects, so the palette is read in
three blocks instead of one flat list of 180 numbers. Boundaries come from the
exam pattern; Botany and Zoology stay one Biology block for the candidate.
"""
import os
import tempfile
from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.models import (Category, Exam, ExamAttempt, ExamPattern, ExamQuestion, ExamResponse,
                               PatternSection)
from apps.exams.sections import palette_sections, subject_group
from apps.questions.models import Question, QuestionOption


def neet_entries(count=180):
    """Printed order of a real NEET paper: 45 physics, 45 chemistry, 90 biology."""
    labels = (["Physics"] * 45 + ["Chemistry"] * 45 + ["Botany"] * 45 + ["Zoology"] * 45)
    return [(number, labels[number - 1]) for number in range(1, count + 1)]


class SubjectGroupTests(SimpleTestCase):
    def test_botany_and_zoology_are_both_biology(self):
        self.assertEqual(subject_group("Botany"), "Biology")
        self.assertEqual(subject_group("Zoology"), "Biology")
        self.assertEqual(subject_group("biology"), "Biology")

    def test_unknown_labels_are_shown_verbatim_and_general_is_ignored(self):
        self.assertEqual(subject_group("Reasoning"), "Reasoning")
        self.assertIsNone(subject_group("General"))
        self.assertIsNone(subject_group(""))


class PaletteSectionTests(TestCase):
    def pattern(self, track):
        return ExamPattern.objects.get(track=track)

    def test_a_neet_paper_gives_physics_chemistry_and_biology(self):
        blocks = palette_sections(SimpleNamespace(pattern=self.pattern("neet")), neet_entries())
        self.assertEqual([block["label"] for block in blocks], ["Physics", "Chemistry", "Biology"])
        self.assertEqual([(block["from"], block["to"]) for block in blocks],
                         [(1, 45), (46, 90), (91, 180)])
        self.assertEqual([block["count"] for block in blocks], [45, 45, 90])

    def test_a_jee_paper_gives_its_three_subjects(self):
        entries = [(number, label) for number, label in
                   [(n, "Physics" if n <= 25 else "Chemistry" if n <= 50 else "Mathematics")
                    for n in range(1, 76)]]
        blocks = palette_sections(SimpleNamespace(pattern=self.pattern("jee")), entries)
        self.assertEqual([block["label"] for block in blocks],
                         ["Physics", "Chemistry", "Mathematics"])
        self.assertEqual([(block["from"], block["to"]) for block in blocks],
                         [(1, 25), (26, 50), (51, 75)])

    def test_without_a_pattern_the_reviewed_labels_are_grouped(self):
        blocks = palette_sections(SimpleNamespace(pattern=None), neet_entries())
        self.assertEqual([(block["label"], block["from"], block["to"]) for block in blocks],
                         [("Physics", 1, 45), ("Chemistry", 46, 90), ("Biology", 91, 180)])

    def test_a_pattern_longer_than_the_paper_is_clipped_not_invented(self):
        blocks = palette_sections(SimpleNamespace(pattern=self.pattern("neet")),
                                  neet_entries(count=90))
        self.assertEqual([(block["label"], block["from"], block["to"]) for block in blocks],
                         [("Physics", 1, 45), ("Chemistry", 46, 90)])

    def test_a_series_test_reads_the_pattern_from_its_series(self):
        pattern = self.pattern("neet")
        exam = SimpleNamespace(series_slot=SimpleNamespace(series=SimpleNamespace(pattern=pattern)))
        blocks = palette_sections(exam, neet_entries())
        self.assertEqual([block["label"] for block in blocks], ["Physics", "Chemistry", "Biology"])
        self.assertEqual((blocks[-1]["from"], blocks[-1]["to"]), (91, 180))

    def test_a_180_question_neet_paper_without_labels_still_divides(self):
        exam = SimpleNamespace(pattern=None, target_type="neet")
        blocks = palette_sections(exam, [(n, "General") for n in range(1, 181)])
        self.assertEqual([(b["label"], b["from"], b["to"]) for b in blocks],
                         [("Physics", 1, 45), ("Chemistry", 46, 90), ("Biology", 91, 180)])

    def test_a_75_question_jee_paper_without_labels_divides_25_25_25(self):
        exam = SimpleNamespace(pattern=None, target_type="jee_main")
        blocks = palette_sections(exam, [(n, "General") for n in range(1, 76)])
        self.assertEqual([(b["label"], b["from"], b["to"]) for b in blocks],
                         [("Physics", 1, 25), ("Chemistry", 26, 50), ("Mathematics", 51, 75)])

    def test_a_short_paper_without_labels_is_not_guessed(self):
        exam = SimpleNamespace(pattern=None, target_type="neet")
        self.assertEqual(palette_sections(exam, [(n, "General") for n in range(1, 91)]), [])

    def test_one_subject_stays_a_flat_grid(self):
        self.assertEqual(palette_sections(SimpleNamespace(pattern=None),
                                          [(n, "Physics") for n in range(1, 46)]), [])
        self.assertEqual(palette_sections(SimpleNamespace(pattern=None), [(1, "Physics")]), [])


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PaletteRenderTests(TestCase):
    """The session page really carries the three blocks to the browser."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(root.name, "media"),
            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "private")))
        self.teacher = User.objects.create_user("palette_teacher", email="palette-t@example.test",
                                                role="TEACHER")
        self.student = User.objects.create_user("palette_student", email="palette-s@example.test",
                                                role="STUDENT", exam_track="neet")
        self.category = Category.objects.create(name="Palette category", slug="palette-category")

        self.pattern = ExamPattern.objects.create(name="Palette 10-question paper", track="neet",
                                                  expected_questions=10, duration_minutes=30)
        for order, label, subject, first, last in (
                (1, "Physics", "Physics", 1, 4),
                (2, "Chemistry", "Chemistry", 5, 7),
                (3, "Botany", "Botany", 8, 10)):
            PatternSection.objects.create(pattern=self.pattern, order=order, label=label,
                                          subject=subject, from_number=first, to_number=last)

        self.exam = Exam.objects.create(
            title="Palette paper", slug="palette-paper", category=self.category,
            creator=self.teacher, target_type="neet",
            status=Exam.ExamStatus.PUBLISHED, is_free=True, duration_minutes=30,
            shuffle_questions=False, image_first_mode=False)
        self.attempt = ExamAttempt.objects.create(
            exam=self.exam, student=self.student,
            expires_at=timezone.now() + timedelta(minutes=25), total_marks=40)
        labels = ["Physics"] * 4 + ["Chemistry"] * 3 + ["Botany"] * 3
        for number, label in enumerate(labels, start=1):
            question = Question.objects.create(
                category=self.category, creator=self.teacher, subject=label, target_type="neet",
                question_text=f"Question {number}", question_type=Question.QuestionType.MCQ_SINGLE)
            QuestionOption.objects.create(question=question, option_key="A", option_text="Yes",
                                          is_correct=True, order=0)
            QuestionOption.objects.create(question=question, option_key="B", option_text="No", order=1)
            exam_question = ExamQuestion.objects.create(
                exam=self.exam, question=question, order=number, section=label,
                positive_marks=4, negative_marks=1)
            ExamResponse.objects.create(attempt=self.attempt, exam_question=exam_question,
                                        order=number)

    def test_the_session_page_renders_three_subject_blocks(self):
        self.client.force_login(self.student)
        page = self.client.get(reverse("exams:exam_session", args=[self.attempt.attempt_uuid]))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["palette_sections"],
                         [{"label": "Physics", "from": 1, "to": 4, "count": 4},
                          {"label": "Chemistry", "from": 5, "to": 7, "count": 3},
                          {"label": "Biology", "from": 8, "to": 10, "count": 3}])
        self.assertContains(page, 'id="palette-sections-data"')
        self.assertContains(page, '"Biology"')
        # The pill row that used to do nothing is gone.
        self.assertNotContains(page, 'id="section-pills"')
