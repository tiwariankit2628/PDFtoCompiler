"""A two-column paper whose last column question must not swallow page furniture.

Coaching papers print a full-width band (difficulty label, total marks, paper
code, standing instructions) under the columns of the first page. It is not
repeated on every page, so the running-head rules cannot see it; a question
that ends the column used to extend to the page bottom and the crop showed the
question with a slab of clipped instructions underneath.
"""
import pymupdf as fitz
from django.test import SimpleTestCase

from .pdf_layout import DigitalQuestionLayout

BAND_TOP, BAND_BOTTOM = 420, 560
BAND_LINES = (
    "Calibrated Difficulty (7.7 / 10)  •  46 Vector",
    "180 Compulsory      Maximum Marks: 720 (+4 / -1)",
    "Questions numbered continuously from Q1 to Q180 across the paper",
    "Incorrect answers incur negative marking of -1 mark for each incorrect response",
)


def add_question(page, x, y, number):
    page.insert_text((x, y), f"{number}. A question numbered {number} about a moving body", fontsize=10)
    page.insert_text((x, y + 14), "and the force that acts on it while it moves.", fontsize=10)
    base = y + 34
    page.insert_text((x, base), f"(1) Choice-{number}-1", fontsize=10)
    page.insert_text((x + 140, base), f"(2) Choice-{number}-2", fontsize=10)
    page.insert_text((x, base + 14), f"(3) Choice-{number}-3", fontsize=10)
    page.insert_text((x + 140, base + 14), f"(4) Choice-{number}-4", fontsize=10)


def banded_paper(*, question_below=False):
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    add_question(page, 30, 80, 1)
    add_question(page, 30, 210, 2)
    add_question(page, 320, 80, 3)
    add_question(page, 320, 210, 4)
    page.draw_rect(fitz.Rect(30, BAND_TOP, 565, BAND_BOTTOM), color=(0.2, 0.2, 0.2), width=0.8)
    for index, line in enumerate(BAND_LINES):
        page.insert_text((36, BAND_TOP + 20 + index * 20), line, fontsize=9)
    if question_below:
        # A real question continues below the band: nothing may be trimmed.
        add_question(page, 30, 620, 5)
        add_question(page, 320, 620, 6)
    return doc.write()


class PageFurnitureTests(SimpleTestCase):
    def layout(self, data):
        doc = fitz.open(stream=data, filetype="pdf")
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        return layout, layout.extract() or []

    def test_the_last_question_of_a_column_ends_above_the_printed_band(self):
        _, questions = self.layout(banded_paper())
        self.assertEqual([q.number for q in questions], [1, 2, 3, 4])
        for question in questions:
            bottom = max(segment.rect.y1 for segment in question.segments)
            self.assertLess(bottom, BAND_TOP,
                            f"question {question.number}'s crop runs into the instruction band")
            self.assertEqual([option["text"] for option in question.options],
                             [f"Choice-{question.number}-{index}" for index in range(1, 5)])

    def test_the_band_text_never_becomes_part_of_a_question(self):
        _, questions = self.layout(banded_paper())
        for question in questions:
            self.assertNotIn("Calibrated Difficulty", question.text)
            self.assertNotIn("Maximum Marks", question.text)
            self.assertNotIn("negative marking", question.text)

    def test_real_work_below_the_band_is_never_trimmed(self):
        """The guard: only a *trailing* band is furniture."""
        doc = fitz.open(stream=banded_paper(question_below=True), filetype="pdf")
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        column = fitz.Rect(0, BAND_TOP - 80, 298, 842)
        # Q5 sits below the band in this column, so nothing is trimmed.
        self.assertEqual(layout._trim_trailing_furniture(0, column), 842)

    def test_a_trailing_band_is_trimmed_from_the_column(self):
        doc = fitz.open(stream=banded_paper(), filetype="pdf")
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        column = fitz.Rect(298, 0, 595, 842)
        cut = layout._trim_trailing_furniture(0, column)
        self.assertLess(cut, BAND_TOP)
        self.assertGreater(cut, BAND_TOP - 40)


def headered_paper():
    """Two pages; page 2 opens with a thin running head above its questions."""
    doc = fitz.open()
    first = doc.new_page(width=595, height=842)
    add_question(first, 30, 80, 1)
    add_question(first, 30, 700, 2)      # ends the page, nothing below it
    second = doc.new_page(width=595, height=842)
    second.insert_text((30, 24), "NEET 2027 MOCK TEST  -  PAGE 2 OF 2", fontsize=6)
    add_question(second, 30, 90, 3)
    add_question(second, 320, 90, 4)
    return doc.write()


class RunningHeadTests(SimpleTestCase):
    def test_a_thin_head_strip_is_furniture_and_body_text_is_not(self):
        doc = fitz.open(stream=headered_paper(), filetype="pdf")
        layout = DigitalQuestionLayout(doc, lambda *args: None)
        self.assertTrue(layout._is_header_band(1, 17.5, 25.8),
                        "the running head would be added to the previous question")
        self.assertFalse(layout._is_header_band(1, 79.0, 93.0),
                         "real question text was mistaken for a running head")
        self.assertFalse(layout._is_header_band(0, 300.0, 420.0))

    def test_the_running_head_never_becomes_question_text(self):
        doc = fitz.open(stream=headered_paper(), filetype="pdf")
        questions = (DigitalQuestionLayout(doc, lambda *args: None).extract() or [])
        for question in questions:
            self.assertNotIn("PAGE 2 OF 2", question.text)


PANEL_LINES = (
    "This test paper contains 180 compulsory multiple choice questions numbered continuously",
    "across the paper; each question carries four marks and one mark is deducted for a wrong",
    "response. All physical constants use standard values unless they are given in the stem.",
    "Calibrated at 7.7 out of 10 after a full review of every stem and every answer choice.",
)


def panelled_paper():
    """A full-width instruction panel above two columns of questions."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for index, text in enumerate(PANEL_LINES):
        page.insert_text((45, 60 + index * 22), text, fontsize=9)
    for y, number in ((280, 1), (400, 2), (500, 3), (580, 4), (660, 5)):
        add_question(page, 30, y, number)
    for y, number in ((280, 6), (400, 7), (500, 8), (580, 9), (660, 10)):
        add_question(page, 300, y, number)
    return doc.write()


class FullWidthPanelTests(SimpleTestCase):
    """A panel that crosses both columns is never a question's continuation."""

    def setUp(self):
        doc = fitz.open(stream=panelled_paper(), filetype="pdf")
        self.questions = DigitalQuestionLayout(doc, lambda *args: None).extract() or []

    def test_a_finished_question_does_not_swallow_the_panel(self):
        self.assertEqual([question.number for question in self.questions], list(range(1, 11)))
        last = next(question for question in self.questions if question.number == 5)
        self.assertEqual(len(last.segments), 1,
                         "the top of the next column was stitched under the question")
        self.assertLess(last.segments[0].rect.y1, 760)

    def test_panel_text_never_becomes_question_text(self):
        for question in self.questions:
            for phrase in ("compulsory", "Calibrated at", "deducted for a wrong"):
                self.assertNotIn(phrase, question.text,
                                 f"question {question.number}'s crop took panel text")

    def test_every_question_keeps_its_own_four_choices(self):
        for question in self.questions:
            self.assertEqual([option["text"] for option in question.options],
                             [f"Choice-{question.number}-{index}" for index in range(1, 5)])
