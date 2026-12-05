"""The 75-question JEE Main pattern: declared sections, refusals and integer answers.

These tests use no PDFs. They pin down the contract that a founder's upload is
checked against, because a wrong section split or a decimal answer in an integer
paper is a scoring bug that a student cannot fix after paying.
"""
import os
import tempfile
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.exams.models import Category, Exam, ExamPattern, ExamQuestion, PatternSection
from apps.exams.patterns import (
    StagedItem, apply_section_types, check_questions, exam_pattern_problems, integer_key_problems,
    plan_by_number, structure_errors,
)
from apps.exams.typed_responses import apply_typed_response
from apps.questions.models import ExtractedQuestion, Question, QuestionPaperUpload


def jee_items(missing=(), duplicate=None, numerical_options=0):
    """A complete, agreeing 75-question paper, with optional deliberate damage."""
    items = []
    for number in range(1, 76):
        numerical = 21 <= number <= 25 or 46 <= number <= 50 or 71 <= number <= 75
        items.append(StagedItem(
            number=number,
            detected_type="numerical" if numerical else "mcq_single",
            option_count=numerical_options if numerical else 4,
        ))
    items = [item for item in items if item.number not in set(missing)]
    if duplicate is not None:
        items.append(StagedItem(number=duplicate, detected_type="mcq_single", option_count=4))
    return items


class PatternStructureTests(TestCase):
    def setUp(self):
        self.pattern = ExamPattern.objects.get(name__startswith="JEE Main 2026")

    def test_seeded_pattern_is_75_questions_in_six_sections(self):
        self.assertEqual(self.pattern.expected_questions, 75)
        self.assertEqual(self.pattern.answer_format, "integer")
        self.assertEqual(structure_errors(self.pattern), [])
        plan = list(self.pattern.sections.all())
        self.assertEqual([section.count for section in plan], [20, 5, 20, 5, 20, 5])

    def test_every_number_maps_to_its_declared_section(self):
        plan = plan_by_number(self.pattern)
        self.assertEqual(plan[1].label, "Physics — Section A")
        self.assertEqual(plan[20].label, "Physics — Section A")
        self.assertEqual(plan[21].label, "Physics — Section B")
        self.assertEqual(plan[46].label, "Chemistry — Section B")
        self.assertEqual(plan[71].label, "Mathematics — Section B")
        self.assertEqual(plan[75].label, "Mathematics — Section B")
        self.assertNotIn(76, plan)
        self.assertTrue(plan[21].is_numerical)
        self.assertFalse(plan[20].is_numerical)

    def test_overlapping_sections_are_reported(self):
        broken = ExamPattern.objects.create(name="Overlap fixture", track="jee", expected_questions=12)
        PatternSection.objects.create(pattern=broken, order=1, label="A", subject="Physics",
                                      question_type="mcq_single", from_number=1, to_number=6)
        PatternSection.objects.create(pattern=broken, order=2, label="B", subject="Physics",
                                      question_type="mcq_single", from_number=6, to_number=10)
        errors = structure_errors(broken)
        self.assertTrue(any("claimed twice" in error for error in errors), errors)
        self.assertTrue(any("belong to no section" in error for error in errors), errors)


class PatternCheckTests(TestCase):
    def setUp(self):
        self.pattern = ExamPattern.objects.get(name__startswith="JEE Main 2026")

    def test_complete_paper_passes_with_no_issues(self):
        report = check_questions(self.pattern, jee_items())
        self.assertTrue(report.ok, report.issues)
        self.assertEqual(report.found_total, 75)
        self.assertEqual([section.found for section in report.sections], [20, 5, 20, 5, 20, 5])
        self.assertTrue(all(section.complete for section in report.sections))

    def test_missing_question_is_named_in_its_section(self):
        report = check_questions(self.pattern, jee_items(missing=(23,)))
        self.assertFalse(report.ok)
        physics_b = report.sections[1]
        self.assertEqual(physics_b.missing, (23,))
        self.assertEqual(physics_b.found, 4)
        self.assertTrue(any("not extracted" in issue for issue in report.issues), report.issues)

    def test_duplicate_number_is_refused(self):
        report = check_questions(self.pattern, jee_items(duplicate=11))
        self.assertFalse(report.ok)
        self.assertEqual(report.duplicates, (11,))

    def test_choices_under_a_numerical_section_are_refused(self):
        report = check_questions(self.pattern, jee_items(numerical_options=4))
        self.assertFalse(report.ok)
        self.assertEqual(report.sections[1].wrong_type, (21, 22, 23, 24, 25))
        self.assertTrue(any("has choices" in issue for issue in report.issues), report.issues)

    def test_three_choice_question_is_refused(self):
        items = jee_items()
        items[0] = StagedItem(number=1, detected_type="mcq_single", option_count=3)
        report = check_questions(self.pattern, items)
        self.assertFalse(report.ok)
        self.assertEqual(report.sections[0].wrong_type, (1,))

    def test_legacy_90_question_paper_is_named_as_the_pre_2025_format(self):
        items = jee_items()
        for number in range(76, 91):
            items.append(StagedItem(number=number, detected_type="numerical", option_count=0))
        report = check_questions(self.pattern, items)
        self.assertFalse(report.ok)
        self.assertIn("pre-2025", " ".join(report.issues))
        self.assertIn("90 questions", " ".join(report.issues))

    def test_numerical_question_without_options_is_accepted(self):
        items = jee_items()
        items[20] = StagedItem(number=21, detected_type="mcq_single", option_count=0)
        self.assertTrue(check_questions(self.pattern, items).ok)


class IntegerKeyTests(TestCase):
    def setUp(self):
        self.pattern = ExamPattern.objects.get(name__startswith="JEE Main 2026")

    def test_decimal_key_is_refused_for_a_numerical_section(self):
        staged = SimpleNamespace(question_number=21, detected_type="numerical", options=[])
        problems = integer_key_problems(self.pattern, [staged], {21: "2.5"})
        self.assertEqual(len(problems), 1)
        self.assertIn("not a whole number", problems[0])

    def test_whole_number_key_is_accepted(self):
        staged = SimpleNamespace(question_number=22, detected_type="numerical", options=[])
        self.assertEqual(integer_key_problems(self.pattern, [staged], {22: "-2"}), [])
        self.assertEqual(integer_key_problems(self.pattern, [staged], {22: "0"}), [])
        self.assertEqual(integer_key_problems(self.pattern, [staged], {22: "5.0"}), [])

    def test_mcq_section_keys_are_not_inspected(self):
        staged = SimpleNamespace(question_number=1, detected_type="mcq_single", options=[])
        self.assertEqual(integer_key_problems(self.pattern, [staged], {1: "B"}), [])


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class IntegerAnswerInputTests(TestCase):
    """A candidate must not be able to store 2.5 in an integer paper."""

    def build(self, answer_format):
        question = SimpleNamespace(question_type="numerical")

        class Response:
            selected_option_id = None
            selected_option_ids = []
            numerical_response = None

        response = Response()
        response.exam_question = SimpleNamespace(question=question, exam=SimpleNamespace(
            answer_format=answer_format, decimal_places=0 if answer_format == "integer" else 6))
        return response

    def test_integer_paper_accepts_whole_and_negative_answers(self):
        for raw in ("5", "-2", "0", "  7 "):
            response = self.build("integer")
            apply_typed_response(response, {"numerical_response": raw})
            self.assertEqual(response.numerical_response, Decimal(raw.strip()))

    def test_integer_paper_refuses_a_decimal_answer(self):
        response = self.build("integer")
        with self.assertRaises(ValidationError):
            apply_typed_response(response, {"numerical_response": "2.5"})
        self.assertIsNone(response.numerical_response)

    def test_decimal_paper_still_accepts_decimals(self):
        response = self.build("decimal")
        apply_typed_response(response, {"numerical_response": "2.5"})
        self.assertEqual(response.numerical_response, Decimal("2.5"))

    def test_empty_answer_clears_instead_of_recording_zero(self):
        response = self.build("integer")
        apply_typed_response(response, {"numerical_response": "4"})
        apply_typed_response(response, {"numerical_response": ""})
        self.assertIsNone(response.numerical_response)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PatternPublishingTests(TestCase):
    """Section assignment and the readiness check read the stored rows, not the request."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=os.path.join(self.root.name, "media"),
                                            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private")))
        self.user = User.objects.create_user("pattern-admin", email="pa@example.test", role="ADMIN")
        self.category = Category.objects.create(name="Pattern fixtures", slug="pattern-fixtures")
        self.pattern = ExamPattern.objects.get(name__startswith="JEE Main 2026")
        self.paper = QuestionPaperUpload.objects.create(
            title="JEE pattern paper", category=self.category, subject="Physics", target_type="jee_main",
            pdf_file=ContentFile(b"%PDF-1.4\n", name="paper.pdf"), uploaded_by=self.user,
            is_classroom_private=True, extraction_mode="local",
        )
        self.questions = {}
        for number in range(1, 76):
            numerical = 21 <= number <= 25 or 46 <= number <= 50 or 71 <= number <= 75
            self.questions[number] = ExtractedQuestion.objects.create(
                paper=self.paper, question_number=number, question_text=f"Question {number}",
                detected_type="mcq_single", options=[] if numerical else [
                    {"key": key, "text": f"Choice {key}"} for key in "ABCD"],
                page_number=1,
            )

    def test_apply_section_types_sets_numerical_sections(self):
        applied, flagged = apply_section_types(self.pattern, list(self.paper.extracted_questions.all()))
        self.assertEqual(set(applied), set(range(21, 26)) | set(range(46, 51)) | set(range(71, 76)))
        self.assertEqual(flagged, [])
        self.questions[21].refresh_from_db()
        self.questions[1].refresh_from_db()
        self.assertEqual(self.questions[21].detected_type, "numerical")
        self.assertEqual(self.questions[1].detected_type, "mcq_single")

    def test_apply_section_types_flags_a_numerical_question_with_choices(self):
        conflict = self.questions[46]
        conflict.options = [{"key": key, "text": f"Choice {key}"} for key in "ABCD"]
        conflict.save(update_fields=["options"])
        applied, flagged = apply_section_types(self.pattern, [conflict])
        self.assertEqual(applied, [46])
        self.assertEqual(flagged, [46])
        conflict.refresh_from_db()
        self.assertEqual(conflict.detected_type, "numerical")
        self.assertTrue(conflict.is_flagged)
        # The printed choices are kept: destroying content to fit a pattern loses
        # the only copy of the question.
        self.assertEqual(len(conflict.options), 4)

    def test_published_exam_is_checked_against_its_pattern(self):
        exam = Exam.objects.create(title="Pattern exam", slug="pattern-exam", category=self.category,
                                   creator=self.user, status=Exam.ExamStatus.PUBLISHED, target_type="jee_main",
                                   duration_minutes=180, answer_format="integer", decimal_places=0)
        plan = plan_by_number(self.pattern)
        for order, number in enumerate(range(1, 76), 1):
            question = Question.objects.create(
                category=self.category, creator=self.user, subject=plan[number].subject,
                question_type=plan[number].question_type, question_text=f"Q{number}",
                is_classroom_snapshot=True, target_type="jee_main",
            )
            ExamQuestion.objects.create(exam=exam, question=question, order=order,
                                        section=plan[number].label,
                                        positive_marks=plan[number].positive_marks,
                                        negative_marks=plan[number].negative_marks)
        self.assertEqual(exam_pattern_problems(exam, self.pattern), [])

        # One question moved to the wrong section is enough to block a sale.
        moved = exam.exam_questions.get(order=21)
        moved.section = "Physics — Section A"
        moved.save(update_fields=["section"])
        problems = exam_pattern_problems(exam, self.pattern)
        self.assertTrue(any("Question 21" in problem for problem in problems), problems)

        # A decimal paper cannot pass an integer pattern.
        moved.section = "Physics — Section B"
        moved.save(update_fields=["section"])
        exam.answer_format = "decimal"
        exam.save(update_fields=["answer_format"])
        self.assertTrue(any("accepts decimal" in problem for problem in exam_pattern_problems(exam, self.pattern)))


# ---------------------------------------------------------------------------
# Founder screen: the gate and the "apply pattern types" action
# ---------------------------------------------------------------------------
import pyotp
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.core.founder_security import encrypt_secret
from apps.core.models import FounderAccess
from apps.exams.models import SeriesSlot, TestSeries
from apps.questions.test_jee_main_workflow import jee_style_pdf

FOUNDER_KEY = Fernet.generate_key().decode()
FOUNDER_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
FOUNDER_PASSWORD = "SyntheticPatternPassword987!"


@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=FOUNDER_KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PatternFounderScreenTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(self.root.name, "public"),
            STATIC_ROOT=os.path.join(self.root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private")))
        self.owner = User.objects.create_superuser("pattern-founder", "pf@example.test", FOUNDER_PASSWORD)
        FounderAccess.objects.create(user=self.owner, is_enabled=True,
                                     encrypted_totp_secret=encrypt_secret(FOUNDER_SECRET))
        self.student = User.objects.create_user("pattern-student", email="ps@example.test",
                                                password=FOUNDER_PASSWORD, role="STUDENT", exam_track="jee")
        self.founder = Client()
        self.founder.force_login(self.owner)
        unlocked = self.founder.post(reverse("founder:verify"), {
            "password": FOUNDER_PASSWORD, "code": pyotp.TOTP(FOUNDER_SECRET).now()})
        self.assertEqual(unlocked.status_code, 302)
        self.pattern = ExamPattern.objects.get(name__startswith="JEE Main 2026")
        self.series = TestSeries.objects.create(track="jee", title="Pattern series", expected_tests=2,
                                                price_paise=0, free_test_count=1, pattern=self.pattern)
        SeriesSlot.objects.create(series=self.series, position=1)
        self.upload()

    def upload(self):
        slot = self.series.slots.get(position=1)
        response = self.founder.post(reverse("founder:series_upload", args=[self.series.pk, slot.pk]), {
            "title": "Synthetic five-question paper", "subject": "Physics", "target_type": "jee_main",
            "image_first": "on",
            "pdf_file": SimpleUploadedFile("paper.pdf", jee_style_pdf(), content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertIsNotNone(slot.source_paper_id)
        self.slot = slot

    def test_a_five_question_paper_cannot_be_published_as_a_75_question_test(self):
        response = self.founder.post(reverse("founder:paper_review", args=[self.slot.source_paper_id]), {
            "duration_minutes": 180, "answer_key_text": "1:A, 2:5, 3:-2, 4:0, 5:B",
            "confirm_review": "on", "acknowledge_images": "on", "acknowledge_review": "on",
        })
        self.slot.refresh_from_db()
        self.assertIsNone(self.slot.exam_id, "An incomplete paper must never become a sold test")
        body = response.content.decode()
        self.assertIn("Pattern check failed", body)

    def test_a_student_cannot_apply_pattern_types(self):
        candidate = Client()
        candidate.force_login(self.student)
        response = candidate.post(reverse("founder:paper_apply_pattern", args=[self.slot.source_paper_id]))
        self.assertEqual(response.status_code, 403)

    def test_the_founder_can_apply_pattern_types(self):
        before = self.slot.source_paper.extracted_questions.filter(detected_type="numerical").count()
        self.assertGreaterEqual(before, 1)
        response = self.founder.post(reverse("founder:paper_apply_pattern", args=[self.slot.source_paper_id]))
        self.assertEqual(response.status_code, 302)
        # Numbers 1-5 sit in "Physics — Section A" of the 75-question pattern, so
        # the declared type (single correct) wins over the extractor's guess.
        types = set(self.slot.source_paper.extracted_questions.values_list("detected_type", flat=True))
        self.assertEqual(types, {"mcq_single"})
