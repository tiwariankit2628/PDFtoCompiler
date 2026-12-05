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
from unittest import skipUnless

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

    @skipUnless(os.environ.get("REG_VERSION_PDF"), "set REG_VERSION_PDF to the real paper")
    def test_real_paper_keeps_every_printed_question(self):
        with open(os.environ["REG_VERSION_PDF"], "rb") as handle:
            questions, logs = self.extract(handle.read())
        self.assertEqual([q.number for q in questions], list(range(1, 76)))
        self.assertFalse([line for line in logs if "jump" in line], logs)
        by_number = {q.number: q for q in questions}
        for number in list(range(1, 21)) + list(range(26, 46)) + list(range(51, 71)):
            self.assertEqual(len(by_number[number].options), 4, number)
        for number in list(range(21, 26)) + list(range(46, 51)) + list(range(71, 76)):
            self.assertEqual(by_number[number].options, [], number)
        self.assertEqual(by_number[70].options[-1]["text"], "3/√2")
        self.assertNotIn("SECTION", by_number[70].text.upper())
        # The printed "SECTION B" heading is attached to the questions below it
        # in the first two subjects; the last page's heading is read from the
        # band above its questions rather than inferred from a column break.
        for number in list(range(21, 26)) + list(range(46, 51)):
            self.assertTrue(by_number[number].numerical_section, number)
        for number in list(range(1, 21)) + list(range(26, 46)) + list(range(51, 71)):
            self.assertFalse(by_number[number].numerical_section, number)


@skipUnless(os.environ.get("REG_VERSION_PDF"), "set REG_VERSION_PDF to the real paper")
class RealPaperPatternTests(TestCase):
    """The uploaded paper must pass the declared 75-question gate after extraction."""

    def test_extraction_satisfies_the_jee_pattern(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(
            MEDIA_ROOT=os.path.join(root.name, "media"),
            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "private"),
        ))
        user = User.objects.create_user("pattern-reader", email="p@example.test", role="ADMIN")
        category = Category.objects.create(name="Gate", slug="gate")
        with open(os.environ["REG_VERSION_PDF"], "rb") as handle:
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
