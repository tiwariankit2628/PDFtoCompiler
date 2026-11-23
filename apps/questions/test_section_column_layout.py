"""Local regressions for question ownership in changing page layouts.

Fixtures are generated in memory. The optional original-paper regression reads
REGRESSION_BANDED_PDF locally; the private PDF is not stored in the repository.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
import re
import tempfile
from threading import Barrier
import time
from types import SimpleNamespace
import unicodedata
from unittest import skipUnless
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.exams.models import Category, ExamAttempt
from .extractor import PDFQuestionExtractor
from .image_first import render_question_crops
from .models import AnswerStatus, ExtractedQuestion, QuestionPaperUpload
from .pdf_layout import DigitalQuestionLayout, _capture_geometric_tables, parse_options
from .pdf_tables import _restore_cell_glyph_order


COLORS = [(255, 0, 0), (0, 180, 0), (0, 0, 255), (255, 0, 255),
          (0, 180, 180), (255, 120, 0), (120, 0, 220), (100, 100, 0)]


def add_item(page, number, x, y, *, prefix=False):
    label = f"Q{number}" if prefix else f"{number}."
    page.insert_text((x, y), f"{label} Which answer belongs to item {number}?", fontsize=9)
    for option in range(1, 5):
        page.insert_text((x + 8, y + 23 + (option - 1) * 16),
                         f"({option}) Choice-{number}-{option}", fontsize=9)
    color = COLORS[(number - 1) % len(COLORS)]
    page.draw_rect(fitz.Rect(x + 205, y + 5, x + 225, y + 25),
                   color=None, fill=tuple(c / 255 for c in color))


def opening_instructions_pdf():
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((40, 50), "A PRACTICE PAPER", fontsize=16)
    for number, y in enumerate((130, 160, 190, 220), 1):
        # The numbers are in separate lines and slightly indented. The
        # instruction text spans both columns, as in many published papers.
        page.insert_text((42, y), f"{number}.", fontsize=8)
        page.insert_text((54, y), "General instruction: candidates should carefully read the entire paper before they begin.", fontsize=8)
    page.insert_text((36, 265), "PART A: PHYSICS", fontsize=10)
    # Deliberately asymmetric margins: the right column begins just after the
    # page midpoint, while the left has a larger outer margin.
    for number, x, y in ((1, 30, 300), (2, 30, 440), (3, 30, 580),
                          (4, 305, 300), (5, 305, 440), (6, 305, 580)):
        add_item(page, number, x, y)
    return doc


def banded_pdf(*, prefix=False, heading=True, reset_numbers=False,
               second_heading="SECTION B: SECOND SUBJECT"):
    doc = fitz.open()
    page = doc.new_page(width=600, height=850)
    if heading:
        page.insert_text((35, 30), "SECTION A: FIRST SUBJECT", fontsize=10)
    for number, x, y in ((1, 30, 80), (2, 30, 220), (3, 330, 80), (4, 330, 220)):
        add_item(page, number, x, y, prefix=prefix)
    if heading:
        page.insert_text((35, 370), second_heading, fontsize=10)
    for number, x, y in ((5, 30, 405), (6, 30, 545), (7, 330, 405), (8, 330, 545)):
        add_item(page, number - 4 if reset_numbers else number, x, y, prefix=prefix)
    return doc


def graphics_only_continuation_pdf():
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((40, 720), "Q1 What does the following diagram show?")
    page = doc.new_page(width=600, height=800)
    page.draw_line((100, 100), (100, 210), color=(1, 0, 0), width=3)
    page.draw_line((100, 210), (230, 210), color=(1, 0, 0), width=3)
    page.draw_line((100, 210), (220, 120), color=(1, 0, 0), width=3)
    page = doc.new_page(width=600, height=800)
    for option, y in enumerate((55, 80, 105, 130), 1):
        page.insert_text((45, y), f"({option}) Choice-{option}")
    page.insert_text((40, 250), "Q2 Another question?")
    for option, y in enumerate((275, 300, 325, 350), 1):
        page.insert_text((45, y), f"({option}) Other-{option}")
    return doc


def source_text(doc, question):
    values = []
    for region in question.source_regions:
        page = doc[region["page"] - 1]
        x0, y0, x1, y1 = region["box"]
        clip = fitz.Rect(x0 * page.rect.width, y0 * page.rect.height,
                         x1 * page.rect.width, y1 * page.rect.height)
        values.append(page.get_text("text", clip=clip, sort=True))
    return "\n".join(values)


def independently_read_simple_choices(doc, question):
    """Read an unambiguous printed four-choice grid directly from source words.

    This deliberately does not use the application's option parser. It is
    used as a coarse independent check on the optional paper, not as a proof
    of transcription, reading order, or mathematical fidelity.
    """
    if len(question.source_regions) != 1:
        return None
    region = question.source_regions[0]
    page = doc[region["page"] - 1]
    x0, y0, x1, y1 = region["box"]
    rect = fitz.Rect(x0 * page.rect.width, y0 * page.rect.height,
                     x1 * page.rect.width, y1 * page.rect.height)
    words = page.get_text("words", clip=rect)
    markers = [(int(match.group(1)), fitz.Rect(word[:4]))
               for word in words if (match := re.fullmatch(r"\(([1-4])\)", word[4].strip()))]
    if len(markers) != 4 or {number for number, _ in markers} != set(range(1, 5)):
        # Some choices contain their own numbered statements. If, and only if,
        # the four option labels are individually bold in the source, use that
        # independent typography to distinguish them from ordinary prose.
        markers = []
        for block in page.get_text("dict", clip=rect)["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    match = re.fullmatch(r"\(([1-4])\)", span.get("text", "").strip())
                    if match and (span.get("flags", 0) & 16 or "bold" in span.get("font", "").lower()):
                        markers.append((int(match.group(1)), fitz.Rect(span["bbox"])))
        if len(markers) != 4 or {number for number, _ in markers} != set(range(1, 5)):
            return None
    rows = []
    for marker in sorted(markers, key=lambda item: (item[1].y0, item[1].x0)):
        if rows and abs(marker[1].y0 - rows[-1][0][1].y0) <= 5:
            rows[-1].append(marker)
        else:
            rows.append([marker])
    result = {}
    for row_index, row in enumerate(rows):
        row.sort(key=lambda item: item[1].x0)
        top = min(box.y0 for _, box in row) - 2
        bottom = min(box.y0 for _, box in rows[row_index + 1]) - 2 if row_index + 1 < len(rows) else rect.y1
        for index, (number, marker) in enumerate(row):
            left = marker.x0 - 3
            right = row[index + 1][1].x0 - 3 if index + 1 < len(row) else rect.x1
            pieces = []
            for word in words:
                box = fitz.Rect(word[:4])
                center = (box.tl + box.br) / 2
                if not (left <= center.x < right and top <= center.y < bottom):
                    continue
                if any((box & label).get_area() >= box.get_area() * .65 for _, label in markers):
                    continue
                pieces.append((box.y0, box.x0, word[4]))
            lines = []
            for piece in sorted(pieces):
                if lines and abs(piece[0] - lines[-1][0][0]) <= 3:
                    lines[-1].append(piece)
                else:
                    lines.append([piece])
            result[number] = " ".join(value for line in lines for _, _, value in sorted(line, key=lambda item: item[1]))
    return [result[number] for number in range(1, 5)]


class ColumnSectionOwnershipTests(SimpleTestCase):
    def assert_isolated_items(self, doc, questions, numbers):
        self.assertEqual([q.number for q in questions], list(numbers))
        for q in questions:
            with self.subTest(number=q.number):
                self.assertIn(f"item {q.number}?", q.text)
                self.assertEqual([o["text"] for o in q.options],
                                 [f"Choice-{q.number}-{i}" for i in range(1, 5)])
                text = source_text(doc, q)
                self.assertIn(f"Choice-{q.number}-4", text)
                self.assertNotIn("General instruction", text)
                self.assertNotIn("SECTION B:", text)
                for other in set(numbers) - {q.number}:
                    self.assertNotIn(f"Choice-{other}-", text)
                crops = render_question_crops(doc, q.source_regions, scale=1.5)
                self.assertTrue(crops)
                pixels = set()
                for _, _, data in crops:
                    with Image.open(io.BytesIO(data)) as image:
                        pixels.update(image.convert("RGB").getdata())
                self.assertIn(COLORS[(q.number - 1) % len(COLORS)], pixels)
                for other in set(numbers) - {q.number}:
                    if (other - 1) % len(COLORS) != (q.number - 1) % len(COLORS):
                        self.assertNotIn(COLORS[(other - 1) % len(COLORS)], pixels)

    def test_opening_instructions_do_not_collapse_a_two_column_page(self):
        doc = opening_instructions_pdf(); self.addCleanup(doc.close)
        layout = DigitalQuestionLayout(doc, lambda _: None)
        questions = layout.extract()
        self.assertEqual(layout._columns_on(0), 2)
        self.assert_isolated_items(doc, questions, range(1, 7))

    def test_bare_numbered_sections_are_read_band_then_column(self):
        doc = banded_pdf(); self.addCleanup(doc.close)
        logs = []
        layout = DigitalQuestionLayout(doc, logs.append)
        questions = layout.extract()
        self.assertEqual(layout._columns_on(0), 2)
        self.assert_isolated_items(doc, questions, range(1, 9))
        self.assertTrue(any("section" in log.lower() and "review" in log.lower() for log in logs), logs)

    def test_prefixed_sections_are_read_band_then_column(self):
        doc = banded_pdf(prefix=True); self.addCleanup(doc.close)
        layout = DigitalQuestionLayout(doc, lambda _: None)
        self.assert_isolated_items(doc, layout.extract(), range(1, 9))

    def test_section_scoring_cues_follow_the_new_band_not_the_previous_item(self):
        doc = banded_pdf(prefix=True, second_heading="SECTION B: MULTIPLE CORRECT"); self.addCleanup(doc.close)
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], list(range(1, 9)))
        self.assertFalse(any(q.multiple_correct_section for q in questions[:4]))
        self.assertTrue(all(q.multiple_correct_section for q in questions[4:]))
        self.assertNotIn("MULTIPLE CORRECT", " ".join(o["text"] for o in questions[3].options))

    def test_prebuilt_ocr_text_geometry_uses_the_same_section_order(self):
        # This tests the OCR-textpage integration with positioned synthetic
        # text; it is not a test of actual Tesseract recognition accuracy.
        doc = banded_pdf(prefix=True); self.addCleanup(doc.close)
        page = doc[0]
        layout = DigitalQuestionLayout(doc, lambda _: None, {0: (page, page.get_textpage())})
        self.assert_isolated_items(doc, layout.extract(), range(1, 9))

    def test_three_column_section_bands_preserve_source_order(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=900, height=850)
        page.insert_text((35, 30), "PART A: FIRST SUBJECT", fontsize=10)
        page.insert_text((35, 370), "PART B: SECOND SUBJECT", fontsize=10)
        for band in range(2):
            for column in range(3):
                for row in range(2):
                    number = band * 6 + column * 2 + row + 1
                    add_item(page, number, 30 + column * 300, 80 + band * 325 + row * 140)
        layout = DigitalQuestionLayout(doc, lambda _: None)
        questions = layout.extract()
        self.assertEqual(layout._columns_on(0), 3)
        self.assert_isolated_items(doc, questions, range(1, 13))

    def test_unlabelled_bands_require_a_clear_gap_and_consecutive_numbers(self):
        doc = banded_pdf(heading=False); self.addCleanup(doc.close)
        logs = []
        layout = DigitalQuestionLayout(doc, logs.append)
        self.assert_isolated_items(doc, layout.extract(), range(1, 9))
        self.assertTrue(any("unlabelled" in message.lower() for message in logs), logs)

    def test_unlabelled_break_does_not_cut_a_crossing_drawing(self):
        doc = banded_pdf(prefix=True, heading=False); self.addCleanup(doc.close)
        # This might be a continuous diagram; a text-only gap is not enough to
        # cut it. Keep the ambiguous layout and warn rather than inventing a
        # boundary or claiming the resulting reading order is trustworthy.
        doc[0].draw_rect(fitz.Rect(60, 290, 75, 396), color=(0, 0, 0), fill=(0, 0, 0))
        logs = []
        layout = DigitalQuestionLayout(doc, logs.append)
        questions = layout.extract()
        self.assertFalse(layout.section_breaks)
        self.assertEqual(len(questions), 8)
        self.assertTrue(any("move backwards" in message.lower() for message in logs), logs)
        self.assertTrue(any("numbering moves backwards" in issue.lower()
                            for question in questions for issue in question.issues))

    def test_heading_does_not_force_a_break_through_a_vector_figure(self):
        doc = banded_pdf(prefix=True); self.addCleanup(doc.close)
        doc[0].draw_rect(fitz.Rect(60, 290, 75, 396), color=(0, 0, 0), fill=(0, 0, 0))
        logs = []
        layout = DigitalQuestionLayout(doc, logs.append)
        questions = layout.extract()
        self.assertFalse(layout.section_breaks)
        self.assertEqual(len(questions), 8)
        self.assertTrue(any("move backwards" in message.lower() for message in logs), logs)

    def test_section_break_does_not_cut_a_long_vertical_graph_stroke(self):
        for heading in (False, True):
            with self.subTest(heading=heading):
                doc = banded_pdf(prefix=True, heading=heading)
                self.addCleanup(doc.close)
                # A long graph axis is indistinguishable from a separator in
                # this location. Preserve the ambiguity rather than cut it.
                doc[0].draw_line((60, 180), (60, 430), color=(0, 0, 0))
                logs = []
                layout = DigitalQuestionLayout(doc, logs.append)
                questions = layout.extract()
                self.assertFalse(layout.section_breaks)
                self.assertEqual(len(questions), 8)
                self.assertTrue(any("move backwards" in message.lower() for message in logs), logs)

    def test_independent_numbering_in_each_section_is_not_deduplicated(self):
        doc = banded_pdf(prefix=True, reset_numbers=True); self.addCleanup(doc.close)
        logs = []
        questions = DigitalQuestionLayout(doc, logs.append).extract()
        self.assertEqual([q.number for q in questions], [1, 2, 3, 4, 1, 2, 3, 4])
        self.assertTrue(any("repeated question numbers" in log.lower() for log in logs), logs)

    def test_table_grid_is_not_expanded_by_a_thin_question_border(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Match the table below.")
        page.draw_rect(fitz.Rect(35, 110, 275, 210))
        page.draw_line((155, 110), (155, 210))
        page.draw_line((35, 140), (275, 140))
        page.draw_line((35, 175), (275, 175))
        for x, y, text in ((45, 130, "Name"), (165, 130, "Value"),
                           (45, 165, "Alpha"), (165, 165, "First"),
                           (45, 200, "Beta"), (165, 200, "Second")):
            page.insert_text((x, y), text, fontsize=9)
        for option in range(1, 5):
            page.insert_text((40, 235 + 19 * option), f"({option}) Option-{option}")
        shape = page.new_shape()
        shape.draw_rect(fitz.Rect(30, 68, 280, 330))
        shape.draw_rect(fitz.Rect(30, 68, 280, 330.3))
        shape.finish(fill=(.8, .8, .8), color=None, even_odd=True)
        shape.commit()
        page.insert_text((30, 380), "Q2 Another question?")
        for option in range(1, 5):
            page.insert_text((40, 380 + 19 * option), f"({option}) Other-{option}")
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertEqual((questions[0].tables[0]["columns"], len(questions[0].tables[0]["rows"])), (2, 3))
        self.assertEqual([o["text"] for o in questions[0].options], [f"Option-{n}" for n in range(1, 5)])
        self.assertFalse(any(figure["source"] == "vector" for figure in questions[0].extra_figures))

    def test_legacy_table_detector_separates_a_grid_from_its_question_border(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Match the table below.")
        # The grid shares the x coordinates of the outer question border.
        # A page-wide detector can otherwise combine them into a bogus grid
        # that includes the answer choices, which must never be swallowed.
        page.draw_rect(fitz.Rect(30, 110, 280, 210))
        page.draw_line((155, 110), (155, 210))
        page.draw_line((30, 140), (280, 140))
        page.draw_line((30, 175), (280, 175))
        for x, y, text in ((45, 130, "Name"), (165, 130, "Value"),
                           (45, 165, "Alpha"), (165, 165, "First"),
                           (45, 200, "Beta"), (165, 200, "Second")):
            page.insert_text((x, y), text, fontsize=9)
        for option in range(1, 5):
            page.insert_text((40, 235 + 19 * option), f"({option}) Option-{option}")
        shape = page.new_shape()
        shape.draw_rect(fitz.Rect(30, 68, 280, 330))
        shape.draw_rect(fitz.Rect(30, 68, 280, 330.3))
        shape.finish(fill=(.8, .8, .8), color=None, even_odd=True)
        shape.commit()
        page.insert_text((30, 380), "Q2 Another question?")
        for option in range(1, 5):
            page.insert_text((40, 380 + 19 * option), f"({option}) Other-{option}")

        original_find_tables = fitz.Page.find_tables
        def legacy_find_tables(page, **kwargs):
            if "use_layout" in kwargs:
                raise TypeError("find_tables() got an unexpected keyword argument 'use_layout'")
            if "paths" in kwargs:
                raise TypeError("find_tables() got an unexpected keyword argument 'paths'")
            return original_find_tables(page, **kwargs)

        with patch.object(fitz.Page, "find_tables", legacy_find_tables):
            questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertEqual((questions[0].tables[0]["columns"], len(questions[0].tables[0]["rows"])), (2, 3))
        self.assertEqual([[cell["text"] for cell in row] for row in questions[0].tables[0]["rows"]],
                         [["Name", "Value"], ["Alpha", "First"], ["Beta", "Second"]])
        self.assertFalse(any("Borderless table inferred" in issue for issue in questions[0].issues))
        self.assertEqual([o["text"] for o in questions[0].options], [f"Option-{n}" for n in range(1, 5)])

    def test_table_text_is_captured_before_other_detections_change_a_legacy_buffer(self):
        state = {"text": None}
        barrier = Barrier(4)

        class LegacyPage:
            def __init__(self, text):
                self.text = text

            def find_tables(self, **kwargs):
                state["text"] = self.text
                time.sleep(.01)  # expose the shared-buffer race if calls overlap
                table = SimpleNamespace(row_count=1, col_count=2,
                                        extract=lambda: [[state["text"], "value"]])
                return SimpleNamespace(tables=[table])

        def capture(text):
            barrier.wait(timeout=5)
            return _capture_geometric_tables(LegacyPage(text))[0]

        labels = ["Alpha", "Beta", "Gamma", "Delta"]
        with ThreadPoolExecutor(max_workers=len(labels)) as executor:
            tables = list(executor.map(capture, labels))
        # Read after all later detections have completed, as the layout does.
        self.assertEqual([table.extract()[0][0] for table in tables], labels)

    def test_table_cell_repairs_only_source_backed_letter_order(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((50, 80), "Silver pattern appears today")
        box = fitz.Rect(40, 60, 400, 100)
        self.assertEqual(_restore_cell_glyph_order(page, box, "Sivler pattern appears today"),
                         "Silver pattern appears today")
        # A new, missing or mathematically different token is never guessed.
        self.assertEqual(_restore_cell_glyph_order(page, box, "Sivler pattern and another token"),
                         "Sivler pattern and another token")
        self.assertEqual(_restore_cell_glyph_order(page, box, "Silver pattern appears 2"),
                         "Silver pattern appears 2")
        self.assertEqual(_restore_cell_glyph_order(page, box, "revliS pattern appears today"),
                         "revliS pattern appears today")  # not a single adjacent swap

    def test_unreferenced_bar_schematic_is_not_converted_to_a_table(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Consider the series connection illustrated below.")
        # Four touching labelled boxes can look like a ruled grid, but the two
        # end boxes span all its rows and the middle is a one-row diagram.
        for box, color in ((fitz.Rect(70, 120, 105, 160), (.9, .8, .8)),
                           (fitz.Rect(105, 128, 195, 152), (.9, .85, .7)),
                           (fitz.Rect(195, 128, 285, 152), (.8, .85, .85)),
                           (fitz.Rect(285, 120, 320, 160), (.8, .85, .9))):
            page.draw_rect(box, color=(0, 0, 0), fill=color)
        for x, label in ((74, "Hot"), (120, "Alpha"), (215, "Beta"), (289, "Cold")):
            page.insert_text((x, 144), label, fontsize=8)
        for number in range(1, 5):
            page.insert_text((50, 200 + number * 25), f"({number}) Option-{number}")
        question = DigitalQuestionLayout(doc, lambda _: None).extract()[0]
        self.assertFalse(question.tables)
        self.assertNotIn("[[table:", question.text)
        self.assertIsNotNone(question.image)
        self.assertEqual([option["text"] for option in question.options], [f"Option-{n}" for n in range(1, 5)])
        self.assertTrue(question.source_regions)

    def test_unaccepted_table_guess_does_not_hide_a_graph(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 The current curve is plotted below.")
        page.draw_line((80, 160), (80, 105), color=(1, 0, 0), width=2)
        page.draw_line((80, 160), (170, 160), color=(1, 0, 0), width=2)
        page.draw_line((80, 160), (160, 110), color=(1, 0, 0), width=2)
        for option in range(1, 5):
            page.insert_text((40, 190 + 20 * option), f"({option}) Option-{option}")
        guess = type("TableGuess", (), {"bbox": (75, 100, 175, 165), "row_count": 2, "col_count": 2})()
        layout = DigitalQuestionLayout(doc, lambda _: None)
        with patch.object(layout, "_ruled_tables", return_value=[guess]), \
                patch("apps.questions.pdf_layout.table_from_pdf", return_value=None):
            question = layout.extract()[0]
        self.assertFalse(question.tables)
        self.assertIsNotNone(question.image)
        self.assertTrue(any("vector diagram" in issue.lower() for issue in question.issues))

    def test_thin_question_container_borders_do_not_merge_unrelated_diagrams(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        for number, y, bottom in ((1, 80, 250), (2, 255, 425)):
            page.insert_text((30, y), f"Q{number} What does the diagram show?")
            for option in range(1, 5):
                page.insert_text((45, y + 90 + (option - 1) * 16), f"({option}) Choice-{number}-{option}")
            shape = page.new_shape()
            shape.draw_rect(fitz.Rect(30, y - 12, 280, bottom - .3))
            shape.draw_rect(fitz.Rect(30, y - 12, 280, bottom))
            shape.finish(fill=(.8, .8, .8), color=None, even_odd=True)
            shape.commit()
            page.draw_line((70, y + 70), (70, y + 20), color=(1, 0, 0), width=2)
            page.draw_line((70, y + 70), (160, y + 70), color=(1, 0, 0), width=2)
            page.draw_line((70, y + 70), (145, y + 25), color=(1, 0, 0), width=2)
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        for question in questions:
            self.assertIsNotNone(question.image)
            x0, y0, x1, y1 = question.primary_image_region["box"]
            self.assertLess(x1 - x0, .3)  # not a whole question/column
            self.assertLess(y1 - y0, .15)
            with Image.open(io.BytesIO(question.image[1])) as image:
                self.assertIn((255, 0, 0), set(image.convert("RGB").getdata()))

    def test_graphics_only_continuation_page_remains_in_original_crops(self):
        doc = graphics_only_continuation_pdf(); self.addCleanup(doc.close)
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertEqual([o["text"] for o in questions[0].options],
                         [f"Choice-{i}" for i in range(1, 5)])
        self.assertEqual([r["page"] for r in questions[0].source_regions], [1, 2, 3])
        self.assertTrue(any("graphics-only" in issue.lower() for issue in questions[0].issues))
        crops = render_question_crops(doc, questions[0].source_regions, scale=1)
        self.assertEqual([page_number for page_number, _, _ in crops], [1, 2, 3])
        with Image.open(io.BytesIO(crops[1][2])) as image:
            self.assertIn((255, 0, 0), set(image.convert("RGB").getdata()))

    def test_repeated_table_caption_never_hides_the_first_question_of_a_column(self):
        """A "List-I / List-II" caption repeats at the same height on every page.

        It used to be mistaken for a running header, which pushed the cropped
        content below the first question of each column and silently dropped
        every question printed at the top of a column (149 -> 151 -> ...).
        """
        doc = fitz.open(); self.addCleanup(doc.close)
        numbers = []
        for _page_index in range(2):
            page = doc.new_page(width=600, height=800)
            page.insert_text((30, 20), "MOCK TEST - CODE H1", fontsize=7)
            for x in (30, 310):
                y = 30  # inside the top 9% band, like the real paper
                for step in range(3):
                    numbers.append(len(numbers) + 1)
                    add_item(page, numbers[-1], x, y)
                    if step == 0:
                        # Printed just under the first question of the column.
                        page.insert_text((x + 5, 62), "List-I            List-II", fontsize=9)
                    y += 250
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], sorted(numbers))
        self.assertEqual(len({q.number for q in questions}), len(numbers))

    def test_unassigned_page_after_complete_question_is_warned_not_guessed(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        add_item(page, 1, 30, 80, prefix=True)
        page = doc.new_page(width=600, height=800)
        page.draw_rect(fitz.Rect(100, 100, 220, 220), fill=(1, 0, 0))
        page = doc.new_page(width=600, height=800)
        add_item(page, 2, 30, 80, prefix=True)
        logs = []
        questions = DigitalQuestionLayout(doc, logs.append).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertNotIn(2, [r["page"] for r in questions[0].source_regions])
        self.assertTrue(any("unnumbered page 2" in log.lower() for log in logs), logs)
        self.assertTrue(any("unnumbered page 2" in issue.lower() for issue in questions[0].issues))

    def test_nested_numbered_steps_do_not_become_separate_choices(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Select the correct sequence.")
        choices = ["(1) Alpha, (2) Beta, (3) Gamma", "(1) Delta, (2) Epsilon",
                   "(1) Zeta, (2) Eta", "(1) Theta, (2) Iota"]
        for number, value in enumerate(choices, 1):
            page.insert_text((50, 110 + number * 35), f"({number}) {value}")
        page.insert_text((30, 320), "Q2 A separate question?")
        for number in range(1, 5):
            page.insert_text((50, 320 + number * 25), f"({number}) Plain-{number}")
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertEqual([option["text"] for option in questions[0].options], choices)
        self.assertTrue(any("source labels" in issue.lower() for issue in questions[0].issues))
        self.assertNotIn("Plain-1", " ".join(option["text"] for option in questions[0].options))

    def test_repeated_line_start_labels_are_not_guessed_as_a_unique_run(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Select a sequence.")
        for number, y, value in ((1, 115, "First choice contains steps:"),
                                  (2, 135, "a possible nested step"),
                                  (3, 155, "another possible nested step"),
                                  (2, 185, "another choice"),
                                  (3, 215, "another choice"),
                                  (4, 245, "last choice")):
            page.insert_text((50, y), f"({number}) {value}")
        layout = DigitalQuestionLayout(doc, lambda _: None)
        question = layout.extract()[0]
        text = question.segments[0].text.replace(question.label, "", 1)
        _, preliminary, offset, _ = parse_options(text)
        question.options = preliminary
        self.assertIsNone(layout._aligned_line_choices(question, text, offset))
        self.assertTrue(any("Option boundaries may be ambiguous" in issue for issue in question.issues))

    def test_nearly_body_sized_positioned_scripts_are_flagged_for_source_review(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Which ion is shown?", fontsize=12)
        page.insert_text((50, 115), "(1) SO", fontsize=12)
        end = 50 + fitz.get_text_length("(1) SO", fontname="helv", fontsize=12)
        page.insert_text((end, 119), "4", fontsize=10.2)  # subscript: 85% of body
        end += fitz.get_text_length("4", fontname="helv", fontsize=10.2)
        page.insert_text((end, 111), "2-", fontsize=10.2)  # superscript charge
        for number, word in ((2, "Second"), (3, "Third"), (4, "Fourth")):
            page.insert_text((50, 115 + (number - 1) * 30), f"({number}) {word}", fontsize=12)
        page.insert_text((30, 300), "Q2 A normal question?", fontsize=12)
        for number in range(1, 5):
            page.insert_text((50, 300 + number * 25), f"({number}) Plain-{number}", fontsize=12)
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2])
        self.assertTrue(any("Mathematical formatting" in issue for issue in questions[0].issues))
        self.assertTrue(any(figure["source"] == "option-source" for figure in questions[0].extra_figures))
        self.assertFalse(any("Mathematical formatting" in issue for issue in questions[1].issues))

    def test_wrapped_choices_keep_their_own_units_with_math_in_the_stem(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=800)
        page.insert_text((30, 80), "Q1 Which value of x is correct?")
        page.insert_text((200, 75), "2", fontsize=6)  # positioned math in the stem
        for number, x, y, value in ((1, 50, 140, 30), (2, 320, 140, 25),
                                     (3, 50, 190, 10), (4, 320, 190, 40)):
            page.insert_text((x, y), f"({number}) speed = {value}")
            page.insert_text((x, y + 15), "m/s")
        question = DigitalQuestionLayout(doc, lambda _: None).extract()[0]
        self.assertTrue(question.segments[0].has_complex_math)
        self.assertEqual([o["text"] for o in question.options],
                         [f"speed = {v} m/s" for v in (30, 25, 10, 40)])
        self.assertTrue(any("wrapped answer" in issue.lower() for issue in question.issues))
        self.assertTrue(any("mathematical formatting" in issue.lower() for issue in question.issues))

    def test_heading_inside_a_normal_column_does_not_reorder_the_page(self):
        doc = fitz.open(); self.addCleanup(doc.close)
        page = doc.new_page(width=600, height=850)
        for number, x, y in ((1, 30, 80), (2, 30, 450), (3, 330, 80), (4, 330, 450)):
            add_item(page, number, x, y, prefix=True)
        page.insert_text((35, 320), "SECTION B: A LINE IN THE LEFT COLUMN", fontsize=10)
        questions = DigitalQuestionLayout(doc, lambda _: None).extract()
        self.assertEqual([q.number for q in questions], [1, 2, 3, 4])
        for q in questions:
            self.assertEqual([o["text"] for o in q.options[:3]],
                             [f"Choice-{q.number}-{i}" for i in range(1, 4)])


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"], CELERY_TASK_ALWAYS_EAGER=True)
class BandedImageFirstWorkflowTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        settings = override_settings(
            MEDIA_ROOT=os.path.join(self.root.name, "public"),
            STATIC_ROOT=os.path.join(self.root.name, "static"),
            PRIVATE_PRACTICE_ROOT=os.path.join(self.root.name, "private"),
        )
        settings.enable()
        self.addCleanup(settings.disable)
        self.teacher = User.objects.create_user(
            username="band_teacher", email="band_teacher@example.test", role=User.Roles.TEACHER, is_staff=True)
        self.student = User.objects.create_user(
            username="band_student", email="band_student@example.test", password="x",
            role=User.Roles.STUDENT, exam_track="neet")
        self.other = User.objects.create_user(
            username="band_other", email="band_other@example.test", password="x",
            role=User.Roles.STUDENT, exam_track="neet")
        self.category = Category.objects.create(name="Band tests", slug="band-tests", is_active=True)
        doc = banded_pdf()
        try:
            self.pdf = doc.write()
        finally:
            doc.close()

    @patch("requests.sessions.Session.request", side_effect=AssertionError("No external calls during local extraction"))
    def test_graphics_only_continuation_is_saved_with_its_source_page(self, _network):
        doc = graphics_only_continuation_pdf()
        try:
            content = doc.write()
        finally:
            doc.close()
        paper = QuestionPaperUpload.objects.create(
            title="Three-part source", category=self.category, subject="Science", uploaded_by=self.teacher,
            image_first=True, target_type="neet",
            pdf_file=SimpleUploadedFile("continuation.pdf", content, content_type="application/pdf"))
        self.assertEqual(PDFQuestionExtractor(paper).extract(), 2, paper.extraction_log)
        item = paper.extracted_questions.get(question_number=1)
        self.assertEqual(item.source_pages, [1, 2, 3])
        self.assertEqual([region["page"] for region in item.source_regions], [1, 2, 3])
        self.assertEqual(list(item.figures.filter(source="question_crop").order_by("page_number")
                              .values_list("page_number", flat=True)), [1, 2, 3])
        self.assertTrue(any("graphics-only" in issue.lower() for issue in item.extraction_issues))

    @patch("requests.sessions.Session.request", side_effect=AssertionError("No external calls during local extraction"))
    def test_teacher_review_and_repeat_extraction_preserve_records(self, _network):
        paper = QuestionPaperUpload.objects.create(
            title="Teacher section test", category=self.category, subject="Science", uploaded_by=self.teacher,
            image_first=True, target_type="neet",
            pdf_file=SimpleUploadedFile("sections.pdf", self.pdf, content_type="application/pdf"))
        self.assertEqual(PDFQuestionExtractor(paper).extract(), 8, paper.extraction_log)
        items = list(paper.extracted_questions.order_by("question_number"))
        self.assertEqual([q.question_number for q in items], list(range(1, 9)))
        for q in items:
            self.assertTrue(q.is_image_first)
            self.assertTrue(q.is_flagged)  # inferred order needs human review
            self.assertEqual(q.correct_option, "")
            self.assertEqual(q.answer_status, AnswerStatus.NEEDS_REVIEW)
            self.assertEqual([o["text"] for o in q.options],
                             [f"Choice-{q.question_number}-{i}" for i in range(1, 5)])
            self.assertTrue(q.figures.filter(source="question_crop").exclude(image="").exists())

        # Flagged questions cannot be approved until the teacher deliberately
        # reviews them. The resulting bank item has no fabricated answer key.
        target = items[4]
        self.client.force_login(self.teacher)
        self.client.post(reverse("questions:extracted_approve", args=[target.pk]))
        target.refresh_from_db()
        self.assertIsNone(target.approved_question)
        self.client.post(reverse("questions:extracted_toggle_flag", args=[target.pk]))
        self.client.post(reverse("questions:extracted_approve", args=[target.pk]))
        target.refresh_from_db()
        self.assertIsNotNone(target.approved_question)
        self.assertFalse(target.approved_question.key_verified)
        self.assertTrue(target.approved_question.is_image_first)
        self.assertTrue(target.approved_question.figures.filter(source="question_crop").exists())

        target.question_text = "Reviewed text retained"
        target.save(update_fields=["question_text"])
        ids = list(paper.extracted_questions.order_by("id").values_list("id", flat=True))
        figures = list(paper.figures.order_by("id").values_list("id", flat=True))
        self.assertEqual(PDFQuestionExtractor(paper).extract(), 0)
        target.refresh_from_db(); paper.refresh_from_db()
        self.assertEqual(target.question_text, "Reviewed text retained")
        self.assertEqual(target.status, ExtractedQuestion.Status.APPROVED)
        self.assertEqual(list(paper.extracted_questions.order_by("id").values_list("id", flat=True)), ids)
        self.assertEqual(list(paper.figures.order_by("id").values_list("id", flat=True)), figures)
        self.assertIn("preserved", paper.extraction_log.lower())

    @patch("requests.sessions.Session.request", side_effect=AssertionError("No external calls during local extraction"))
    def test_student_upload_review_cbt_resume_and_private_crops(self, _network):
        self.client.force_login(self.student)
        response = self.client.post(reverse("questions:practice_upload"), {
            "title": "Student section test", "subject": "Biology", "target_type": "neet", "image_first": "on",
            "pdf_file": SimpleUploadedFile("sections.pdf", self.pdf, content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        paper = QuestionPaperUpload.objects.get(uploaded_by=self.student, is_student_private=True)
        self.assertEqual(paper.status, QuestionPaperUpload.ProcessingStatus.EXTRACTED, paper.extraction_log)
        self.assertEqual(paper.extracted_questions.count(), 8)
        self.assertEqual(paper.figures.filter(source="question_crop").exclude(private_image="").count(), 8)
        self.assertFalse(paper.figures.filter(source="question_crop").exclude(image="").exists())
        response = self.client.post(reverse("questions:practice_settings", args=[paper.pk]), {
            "duration_minutes": "30", "answer_key_text": "", "confirm_answer_key": "on",
            "acknowledge_review": "on", "passing_percentage": "0",
        })
        self.assertEqual(response.status_code, 302)
        paper.refresh_from_db()
        exam = paper.practice_exam
        self.assertEqual(exam.questions.count(), 8)
        self.assertFalse(exam.questions.filter(key_verified=True).exists())
        self.client.post(reverse("exams:exam_start", args=[exam.slug]))
        attempt = ExamAttempt.objects.get(exam=exam, status=ExamAttempt.AttemptStatus.IN_PROGRESS)
        expiry = attempt.expires_at
        session = self.client.get(reverse("exams:exam_session", args=[attempt.attempt_uuid]))
        self.assertEqual(session.status_code, 200)
        questions = session.context["questions_data"]
        self.assertEqual(len(questions), 8)
        for q in questions:
            self.assertTrue(q["image_first"] and q["crop_urls"])
            self.assertEqual([o["key"] for o in q["options"]], list("ABCD"))
            self.assertTrue(all("is_correct" not in option for option in q["options"]))
        crop_url = questions[0]["crop_urls"][0]
        self.assertEqual(self.client.get(crop_url).status_code, 200)
        self.client.get(reverse("exams:exam_session", args=[attempt.attempt_uuid]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.expires_at, expiry)
        response_row = attempt.responses.order_by("order").first()
        option = response_row.exam_question.question.options.first()
        saved = self.client.post(reverse("exams:exam_save_answer", args=[attempt.attempt_uuid]),
                                 data=json.dumps({"response_id": response_row.id, "selected_option_id": option.id,
                                                  "action": "save_next"}), content_type="application/json")
        self.assertEqual(saved.status_code, 200)
        attempt.submit_attempt()
        response_row.refresh_from_db()
        self.assertIsNone(response_row.is_correct)  # no human-confirmed key
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(crop_url).status_code, 404)


BANDED_PDF = os.environ.get("REGRESSION_BANDED_PDF", "")


@skipUnless(BANDED_PDF and os.path.isfile(BANDED_PDF), "Optional local banded-PDF regression")
class OptionalBandedPaperTests(SimpleTestCase):
    def test_original_number_labels_and_crops_are_isolated(self):
        with fitz.open(BANDED_PDF) as doc:
            self.assertEqual(len(doc), 22, "This optional regression is for the 22-page supplied paper.")
            labels = []
            for page_index, page in enumerate(doc):
                for block in page.get_text("dict")["blocks"]:
                    if block["type"] != 0:
                        continue
                    for line in block["lines"]:
                        value = "".join(span["text"] for span in line["spans"]).strip()
                        match = re.match(r"^(\d{1,3})\.(?:\s|$)", value)
                        box = fitz.Rect(line["bbox"])
                        # The paper uses the outer margin of each column for
                        # question labels; the numbered instructions are inset.
                        if match and (abs(box.x0 / page.rect.width - .05) < .006 or
                                      abs(box.x0 / page.rect.width - .509) < .006):
                            labels.append((int(match.group(1)), page_index + 1, box))
            self.assertEqual(sorted(number for number, _, _ in labels), list(range(1, 181)))
            questions = DigitalQuestionLayout(doc, lambda _: None).extract()
            self.assertEqual([q.number for q in questions], list(range(1, 181)))
            for q in questions:
                with self.subTest(number=q.number):
                    self.assertEqual(len(q.options), 4)
                    self.assertTrue(all(option["text"].strip() for option in q.options))
                    owners = []
                    for region in q.source_regions:
                        page = doc[region["page"] - 1]
                        x0, y0, x1, y1 = region["box"]
                        clip = fitz.Rect(x0 * page.rect.width, y0 * page.rect.height,
                                         x1 * page.rect.width, y1 * page.rect.height)
                        owners.extend(number for number, number_page, box in labels
                                      if number_page == region["page"] and clip.contains((box.tl + box.br) / 2))
                    self.assertEqual(owners, [q.number])
            for number in (1, 5):
                expected = independently_read_simple_choices(doc, questions[number - 1])
                self.assertIsNotNone(expected, f"Q{number}: source choice geometry")
                self.assertEqual([option["text"] for option in questions[number - 1].options], expected)
            # A separate word-geometry reader compares alphanumeric tokens for
            # every choice, including nested numbered statements. It ignores
            # token order and punctuation, so it is an ownership check, not a
            # proof of transcription or superscript/subscript fidelity.
            tokens = lambda value: Counter(re.findall(r"[^\W\d_]+|\d", unicodedata.normalize("NFKC", value).casefold()))
            for question in questions:
                expected = independently_read_simple_choices(doc, question)
                self.assertIsNotNone(expected, f"Q{question.number}: source choice geometry")
                for source, option in zip(expected, question.options):
                    self.assertEqual(tokens(source), tokens(option["text"]), f"Q{question.number}: option ownership")
            for number in (55, 65):
                question = questions[number - 1]
                self.assertTrue(any("Mathematical formatting" in issue for issue in question.issues))
                self.assertTrue(any(figure["source"] == "option-source" for figure in question.extra_figures))
            for number in (2, 4, 5, 43, 45):
                self.assertIsNotNone(questions[number - 1].image, f"Q{number}: vector diagram")
            schematic = questions[13]
            self.assertFalse(schematic.tables, "A labelled diagram must not be converted into a table")
            self.assertTrue(schematic.image or any(figure["source"] == "stem-ink" for figure in schematic.extra_figures))
            for number in (91, 138):
                question = questions[number - 1]
                table = question.tables[0]
                self.assertEqual((table["columns"], len(table["rows"])), (2, 5))
                self.assertIn("[[table:1]]", question.text)
                page_index, box, _ = question.table_regions[0]
                original = doc[page_index].get_text("text", clip=box, sort=True)
                cells = " ".join(cell["text"] for row in table["rows"] for cell in row)
                tokens = lambda value: Counter(re.findall(r"\w+|[^\w\s]", value, flags=re.UNICODE))
                self.assertEqual(tokens(original), tokens(cells), f"Q{number}: table source tokens")
            # A short PDF containing only this first page must not lose its
            # leading questions when the two column margins differ.
            single = fitz.open()
            try:
                single.insert_pdf(doc, from_page=0, to_page=0)
                isolated = DigitalQuestionLayout(single, lambda _: None).extract()
                self.assertEqual([q.number for q in isolated], list(range(1, 7)))
            finally:
                single.close()
