"""Regression: integer-value sections in a two-column paper.

A real JEE mock (``REG_VERSION_PDF`` when set) printed 20 MCQs and 5 integer
questions per subject in two columns, with a full-width "SECTION B" heading
above the integer block. Three failures showed up there and are reproduced by
the in-memory fixture below:

1. the integer labels lost the margin vote (they print a blank, not choices),
   so the numbers jumped *and* their text was glued to the last MCQ;
2. the full-width heading was cut in half by the column clips and became part
   of the previous question's option C/D;
3. the printed answer box ("Numerical Value: [ ____ ] (Nearest Integer ...)")
   was stored as part of the stem the student would read.
"""
import os
import re
import tempfile

import pymupdf as fitz
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.models import User
from apps.exams.models import Category, ExamPattern
from apps.exams.patterns import apply_section_types, check_paper_questions

from .extractor import PDFQuestionExtractor
from .models import QuestionPaperUpload
from .pdf_layout import DigitalQuestionLayout


HEADING = ("SECTION B — Numerical Value Questions (All 5 Compulsory | "
           "Round to Nearest Integer | +4 / −1)")
PROMPT = "Numerical Value: [ _________ ] (Nearest Integer | +4 / −1)"


def _mcq(page, number, x, y):
    page.insert_text((x, y), f"{number}. Which option answers item {number}?", fontsize=9)
    for option in range(1, 5):
        page.insert_text((x + 10, y + 14 + (option - 1) * 13),
                         f"({option}) Choice {number}-{option}", fontsize=9)


def _numerical(page, number, x, y):
    page.insert_text((x, y), f"{number}. A quantity is measured; its value is ______.", fontsize=9)
    page.insert_text((x + 4, y + 16), PROMPT, fontsize=8)


def two_column_numerical_pdf():
    """Two columns of MCQs, a full-width heading, then integer questions."""
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    for index, number in enumerate((1, 2, 3)):
        _mcq(page, number, 36, 70 + index * 115)
    for index, number in enumerate((4, 5, 6)):
        _mcq(page, number, 320, 70 + index * 115)
    page.insert_text((40, 430), HEADING, fontsize=8)
    for index, number in enumerate((7, 8)):
        _numerical(page, number, 36, 470 + index * 100)
    for index, number in enumerate((9, 10)):
        _numerical(page, number, 320, 470 + index * 100)
    data = doc.tobytes()
    doc.close()
    return data



def short_first_line_pdf():
    """A last page whose right column holds only integer questions.

    Every label here opens with a fragment shorter than a clue ("5. If I = ∫−2")
    and wraps the rest of the stem onto the next line, exactly as the real JEE
    mocks do on their final page.
    """
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    for column, first in ((36, 1), (320, 3)):
        for index in range(2):
            number = first + index
            y = 70 + index * 130
            page.insert_text((column, y), f"{number}. Which option answers item {number}?", fontsize=9)
            for option in range(1, 5):
                page.insert_text((column + 10, y + 14 + (option - 1) * 13),
                                 f"({option}) Choice {number}-{option}", fontsize=9)
    page = doc.new_page(width=600, height=800)
    page.insert_text((36, 60), HEADING, fontsize=8)
    page.insert_text((36, 100), "5. If I = ∫−2", fontsize=9)
    page.insert_text((90, 100), "3 |x² − 1| dx, then the integer value of 3I is", fontsize=9)
    page.insert_text((36, 114), "______.", fontsize=9)
    page.insert_text((40, 132), PROMPT, fontsize=8)
    page.insert_text((320, 100), "6. If a = 2", fontsize=9)
    page.insert_text((376, 100), "7 and b = 3, the integer a + b is ______.", fontsize=9)
    page.insert_text((324, 132), PROMPT, fontsize=8)
    page.insert_text((320, 180), "7. The number of ways to seat 5 people", fontsize=9)
    page.insert_text((320, 194), "in a row is ______.", fontsize=9)
    page.insert_text((324, 212), PROMPT, fontsize=8)
    page.insert_text((320, 260), "8. The sum of 2 and 3 is ______.", fontsize=9)
    page.insert_text((324, 278), PROMPT, fontsize=8)
    return doc.tobytes()


class NumericalSectionLayoutTests(SimpleTestCase):
    def extract(self, data):
        doc = fitz.open(stream=data, filetype="pdf")
        self.addCleanup(doc.close)
        logs = []
        questions = DigitalQuestionLayout(doc, logs.append).extract()
        return questions, logs

    def test_integer_questions_keep_their_own_print_evidence(self):
        questions, logs = self.extract(two_column_numerical_pdf())
        self.assertEqual([q.number for q in questions], list(range(1, 11)))
        by_number = {q.number: q for q in questions}
        for number in range(1, 7):
            self.assertEqual(len(by_number[number].options), 4, number)
        for number in range(7, 11):
            self.assertEqual(by_number[number].options, [], number)
            self.assertNotIn("Choice", by_number[number].text)
        self.assertFalse([line for line in logs if "jump" in line], logs)

    def test_full_width_heading_never_becomes_an_option(self):
        questions, _ = self.extract(two_column_numerical_pdf())
        for question in questions:
            self.assertNotIn("SECTION B", question.text.upper(), question.number)
            for option in question.options:
                self.assertNotIn("Compulsory", option["text"], question.number)
                self.assertNotIn("Numerical Value", option["text"], question.number)

    def test_printed_answer_box_is_not_part_of_the_stem(self):
        questions, _ = self.extract(two_column_numerical_pdf())
        for question in questions:
            if question.number >= 7:
                self.assertIn("______", question.text)
                self.assertIsNone(re.search(r"(?i)numerical value|nearest integer", question.text),
                                  question.text)

    def test_real_papers_keep_every_printed_question(self):
        """REG_VERSION_PDF, REG_VERSION_PDF_2, ... point at real JEE papers."""
        paths = [(name, value) for name, value in sorted(os.environ.items())
                 if name.startswith("REG_VERSION_PDF") and value]
        if not paths:
            self.skipTest("set REG_VERSION_PDF (and _2, _3 …) to real papers")
        for name, path in paths:
            with self.subTest(paper=name):
                with open(path, "rb") as handle:
                    questions, logs = self.extract(handle.read())
                self.assertEqual([q.number for q in questions], list(range(1, 76)), path)
                self.assertFalse([line for line in logs
                                  if "jump" in line or "backwards" in line], logs)
                by_number = {q.number: q for q in questions}
                mcq = list(range(1, 21)) + list(range(26, 46)) + list(range(51, 71))
                numerical = list(range(21, 26)) + list(range(46, 51)) + list(range(71, 76))
                for number in mcq:
                    self.assertEqual(len(by_number[number].options), 4, (path, number))
                for number in numerical:
                    self.assertEqual(by_number[number].options, [], (path, number))
                for question in questions:
                    self.assertIsNone(re.search(r"(?m)^\s*(?:SECTION|PART)\s+[A-Z0-9]",
                                                question.text, re.I),
                                      (path, question.number, question.text[:80]))
                    self.assertIsNone(re.search(r"(?i)nearest integer", question.text),
                                      (path, question.number))


class RealPaperPatternTests(TestCase):
    """The uploaded paper must pass the declared 75-question gate after extraction."""

    def test_extraction_satisfies_the_jee_pattern(self):
        paths = [(name, value) for name, value in sorted(os.environ.items())
                 if name.startswith("REG_VERSION_PDF") and value]
        if not paths:
            self.skipTest("set REG_VERSION_PDF (and _2, _3 …) to real papers")
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(root.name, "media"),
            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "private"),
        ))
        user = User.objects.create_user("pattern-reader", email="p@example.test", role="ADMIN")
        category = Category.objects.create(name="Gate", slug="gate")
        name, path = paths[0]
        with open(path, "rb") as handle:
            data = handle.read()
        paper = QuestionPaperUpload.objects.create(
            title="JEE mock", category=category, subject="Physics", target_type="jee_main",
            pdf_file=SimpleUploadedFile("paper.pdf", data, content_type="application/pdf"),
            private_pdf_file=SimpleUploadedFile("paper-private.pdf", data,
                                               content_type="application/pdf"),
            uploaded_by=user, is_classroom_private=True, image_first=True, extraction_mode="local",
        )
        self.assertEqual(PDFQuestionExtractor(paper).extract(), 75)
        questions = list(paper.extracted_questions.order_by("question_number"))
        pattern = ExamPattern.objects.get(track="jee", expected_questions=75)
        report = check_paper_questions(pattern, questions)
        self.assertTrue(report.ok, report.issues)
        # Extraction already labels every printed number correctly, so the
        # pattern has nothing to repair: no type rewrites and no conflicts.
        applied, flagged = apply_section_types(pattern, questions)
        self.assertEqual((applied, flagged), ([], []))


class CropOwnershipTests(SimpleTestCase):
    """A question's crop may never show another printed question."""

    def test_a_segment_that_runs_into_the_next_question_is_cut(self):
        """Simulate the miss a reviewer sees as one carton holding five questions.

        The layout pass runs once; then one question's segment is stretched over
        a later printed label in the same column, exactly as it is when anchor
        selection misses a number, and the trim pass has to stop it.
        """
        doc = fitz.open(stream=two_column_numerical_pdf(), filetype="pdf")
        self.addCleanup(doc.close)
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        questions = layout.extract() or []
        first = questions[0]
        # A label in the same column and above the choice-style numbers, so the
        # "2) ..." guard cannot apply.
        label = next(anchor for anchor in layout.numbered
                     if anchor.page_index == 0 and anchor.number > 5
                     and anchor.rect.x0 < 300)
        stretched = fitz.Rect(first.segments[0].rect.x0, first.segments[0].rect.y0,
                              300, label.rect.y1)
        first.segments[0].rect = stretched
        first.segments[0].text = layout._text_in_rect(0, stretched)
        first.issues.clear()

        layout._trim_following_questions(first)

        self.assertLess(first.segments[0].rect.y1, label.rect.y0)
        joined = " ".join(first.issues)
        self.assertIn(f"stopped at question {label.number}", joined)
        self.assertNotIn(f"item {label.number}", first.segments[0].text)

class ShortLabelRecoveryTests(SimpleTestCase):
    """A wrapped stem must not make its question look like a stray label."""

    def test_questions_with_a_short_first_line_are_still_recovered(self):
        doc = fitz.open(stream=short_first_line_pdf(), filetype="pdf")
        self.addCleanup(doc.close)
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        questions = layout.extract() or []
        self.assertEqual([question.number for question in questions], list(range(1, 9)))
        fifth = next(question for question in questions if question.number == 5)
        self.assertIn("integer value of 3I", fifth.text)
        self.assertNotIn("If a = 2", fifth.text)
        # The last page's right column must not be folded into the wider left
        # crop: each question keeps its own column.
        for question in questions[4:]:
            for segment in question.segments:
                self.assertGreater(segment.rect.y1 - segment.rect.y0, 2)
        seventh = next(question for question in questions if question.number == 7)
        self.assertLess(seventh.segments[0].rect.y1, 250)
