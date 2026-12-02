"""A cover page with numbered instructions must not hide the paper's questions.

Coaching papers open with an "IMPORTANT INSTRUCTIONS FOR CANDIDATES" panel whose
paragraphs are numbered by bare labels ("1." "2." "3." "4.") printed in a margin
column, slightly inset from the question margin. Those labels are not questions.
When they win the anchor selection, the paper's real questions 1-4 at the outer
margin disappear and the first surviving crop starts at the instruction panel and
runs over the whole page.
"""
import pymupdf as fitz
from django.test import SimpleTestCase

from .pdf_layout import DigitalQuestionLayout

INSTRUCTION_X = 45
QUESTION_X, RIGHT_X = 30, 300
INSTRUCTION_LINES = (
    "This paper has 180 compulsory questions.",
    "Each correct answer carries four marks.",
    "Use standard constants unless given.",
    "Calibrated at 7.8 out of 10 after review.",
)


def add_question(page, x, y, number):
    page.insert_text((x, y), f"{number}. A body of mass {number} kg moves along a straight line",
                     fontsize=10)
    page.insert_text((x, y + 14), "with constant acceleration while a force acts on it.",
                     fontsize=10)
    base = y + 34
    page.insert_text((x, base), f"(1) Choice-{number}-1", fontsize=10)
    page.insert_text((x + 130, base), f"(2) Choice-{number}-2", fontsize=10)
    page.insert_text((x, base + 14), f"(3) Choice-{number}-3", fontsize=10)
    page.insert_text((x + 130, base + 14), f"(4) Choice-{number}-4", fontsize=10)


def cover_paper():
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((30, 40), "NEET 2027 MOCK TEST  -  CODE A1", fontsize=11)
    page.insert_text((INSTRUCTION_X, 120), "IMPORTANT INSTRUCTIONS FOR CANDIDATES", fontsize=10)
    for index, line in enumerate(INSTRUCTION_LINES):
        top = 132 + index * 22
        page.insert_text((INSTRUCTION_X, top), f"{index + 1}.", fontsize=10)
        page.insert_text((55, top), line, fontsize=10)
    # The paper's own questions: outer margin, two columns, continuing numbers.
    for y, number in ((238, 1), (380, 2), (495, 3), (563, 4), (640, 5)):
        add_question(page, QUESTION_X, y, number)
    for y, number in ((238, 6), (354, 7), (429, 8), (552, 9), (640, 10)):
        add_question(page, RIGHT_X, y, number)
    return doc.write()


def cover_paper_same_row():
    """The same cover, but both columns start their questions at one height."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((30, 40), "NEET 2027 MOCK TEST  -  CODE A1", fontsize=11)
    page.insert_text((INSTRUCTION_X, 120), "IMPORTANT INSTRUCTIONS FOR CANDIDATES", fontsize=10)
    for index, line in enumerate(INSTRUCTION_LINES):
        top = 132 + index * 22
        page.insert_text((INSTRUCTION_X, top), f"{index + 1}.", fontsize=10)
        page.insert_text((55, top), line, fontsize=10)
    for y, number in ((238, 1), (380, 2), (495, 3), (563, 4), (640, 5)):
        add_question(page, QUESTION_X, y, number)
    for y, number in ((238, 6), (380, 7), (495, 8), (563, 9), (640, 10)):
        add_question(page, RIGHT_X, y, number)
    return doc.write()


class CoverInstructionsTests(SimpleTestCase):
    def setUp(self):
        doc = fitz.open(stream=cover_paper(), filetype="pdf")
        self.layout = DigitalQuestionLayout(doc, lambda *args: None)
        self.questions = self.layout.extract() or []

    def test_every_question_is_found_including_the_first_ones(self):
        self.assertEqual([question.number for question in self.questions],
                         list(range(1, 11)))

    def test_instruction_numbers_never_become_questions(self):
        for question in self.questions:
            for phrase in ("IMPORTANT INSTRUCTIONS", "compulsory",
                           "Calibrated at", "four marks"):
                self.assertNotIn(phrase, question.text,
                                 f"question {question.number}'s crop took instruction text")

    def test_a_crop_holds_only_its_own_question(self):
        for question in self.questions:
            self.assertEqual([option["text"] for option in question.options],
                             [f"Choice-{question.number}-{index}" for index in range(1, 5)])
        by_number = {question.number: question for question in self.questions}
        # Q1 must start below the instruction panel and stop before Q2 starts.
        first = by_number[1].segments[0].rect
        self.assertGreater(first.y0, 220)
        self.assertLess(first.y1, by_number[2].segments[0].rect.y0 + 1)
        for number in (1, 2, 3, 4):
            crop = by_number[number].segments[0].rect
            self.assertLess(crop.y1 - crop.y0, 160,
                            f"question {number}'s crop spans more than its own question")


class SameRowCoverTests(SimpleTestCase):
    """Both columns can start at the same height; that must not break recovery.

    A cover panel numbers its instructions 1-4 and the real questions 1-4 start
    lower, at the same height in both columns. Reading "the next anchor" across
    columns then finds a zero-height region, which used to hide questions 1-4.
    """

    def setUp(self):
        doc = fitz.open(stream=cover_paper_same_row(), filetype="pdf")
        self.questions = DigitalQuestionLayout(doc, lambda *args: None).extract() or []

    def test_the_first_questions_of_both_columns_are_found(self):
        self.assertEqual([question.number for question in self.questions],
                         list(range(1, 11)))

    def test_a_crop_starts_below_the_cover_panel(self):
        for question in self.questions:
            for segment in question.segments:
                if segment.page_index != 0:
                    continue
                self.assertGreater(segment.rect.y0, 220,
                                   f"question {question.number}'s crop starts inside the panel")

    def test_the_panel_text_stays_out_of_every_question(self):
        for question in self.questions:
            for phrase in ("IMPORTANT INSTRUCTIONS", "Calibrated at", "compulsory"):
                self.assertNotIn(phrase, question.text)
