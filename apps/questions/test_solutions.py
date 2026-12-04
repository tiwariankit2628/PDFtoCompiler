"""Local solutions extraction: numbered cuts, cleaning and safe application."""
import io

import fitz
from PIL import Image
from django.test import SimpleTestCase

from apps.questions import solutions


def solutions_pdf(pages):
    """Build a synthetic solutions PDF: [[line, ...], ...] one list per page."""
    with fitz.open() as doc:
        for lines in pages:
            page = doc.new_page(width=600, height=800)
            y = 60
            for text in lines:
                page.insert_text((40, y), text, fontsize=10)
                y += 24
        return doc.write()


class SolutionParsingTests(SimpleTestCase):
    def test_each_numbered_solution_is_cut_from_its_page(self):
        data = solutions_pdf([[
            "1. Use the dimensions of force and velocity.",
            "2. Two plus three is five.",
            "12. Answer follows from the work-energy theorem.",
        ]])
        blocks, pages = solutions.extract_blocks(data)
        self.assertEqual(pages, 1)
        self.assertEqual(sorted(blocks), [1, 2, 12])
        self.assertIn("work-energy", blocks[12].text)
        for block in blocks.values():
            self.assertEqual(len(block.segments), 1)
            segment = block.segments[0]
            self.assertEqual(segment["page"], 1)
            x0, y0, x1, y1 = segment["box"]
            self.assertLess(x0, x1)
            self.assertLess(y0, y1)
            # The cut stays inside the printed page.
            self.assertGreaterEqual(x0, 0)
            self.assertLessEqual(x1, 600)
            self.assertLessEqual(y1, 800)

    def test_a_decimal_value_never_starts_a_new_solution(self):
        data = solutions_pdf([[
            "1. Observed reading = 2.4 + (5 x 0.01) = 2.45 cm.",
            "2.42 cm is the true reading.",
            "2.5 x 10^5 Pa is printed next.",
        ]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1])
        self.assertIn("2.42 cm", blocks[1].text)
        self.assertIn("10^5 Pa", blocks[1].text)

    def test_a_page_footer_never_stretches_the_cut(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            page.insert_text((40, 60), "1. Short solution.", fontsize=10)
            page.insert_text((40, 740), "Page 1 of 2", fontsize=8)
            data = doc.write()
        blocks, _ = solutions.extract_blocks(data)
        bottom = blocks[1].segments[0]["box"][3]
        self.assertLess(bottom, 200, "the footer must not be part of the solution cut")

    def test_a_two_column_sheet_never_mixes_its_columns(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            page.insert_text((40, 60), "1. Left column solution.", fontsize=10)
            page.insert_text((40, 78), "Continues here on the left.", fontsize=10)
            page.insert_text((330, 60), "2. Right column solution.", fontsize=10)
            page.insert_text((330, 78), "Continues here on the right.", fontsize=10)
            page.insert_text((40, 130), "3. Left column, next card.", fontsize=10)
            data = doc.write()
        blocks, _ = solutions.extract_blocks(data)
        left = blocks[1].segments[0]["box"]
        right = blocks[2].segments[0]["box"]
        self.assertLess(left[2], 300, "the left cut must stop before the right column")
        self.assertGreater(right[0], 300, "the right cut must start after the left column")
        self.assertIn("Left column solution", blocks[1].text)
        self.assertNotIn("Right column", blocks[1].text)

    def test_a_printed_card_is_used_as_the_exact_cut(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            page.draw_rect(fitz.Rect(40, 50, 290, 140), color=(0.6, 0.6, 0.6), fill=(0.97, 0.98, 0.99))
            page.insert_text((50, 70), "1. A solution printed inside its own card.", fontsize=10)
            page.insert_text((50, 88), "Second line of the same card.", fontsize=10)
            page.draw_rect(fitz.Rect(40, 160, 290, 230), color=(0.6, 0.6, 0.6), fill=(0.97, 0.98, 0.99))
            page.insert_text((50, 180), "2. The next card.", fontsize=10)
            data = doc.write()
        blocks, _ = solutions.extract_blocks(data)
        x0, y0, x1, y1 = blocks[1].segments[0]["box"]
        self.assertAlmostEqual(x0, 40, delta=3)
        self.assertAlmostEqual(y0, 50, delta=3)
        self.assertAlmostEqual(x1, 290, delta=3)
        self.assertAlmostEqual(y1, 140, delta=3)
        self.assertLess(blocks[2].segments[0]["box"][1], 200)

    def test_a_repeated_question_number_is_reported_and_not_merged(self):
        data = solutions_pdf([["1. First solution.", "1. A second solution with the same number."]])
        report = {}
        blocks, _ = solutions.extract_blocks(data, report=report)
        self.assertEqual(sorted(blocks), [1])
        self.assertIn("First solution", blocks[1].text)
        self.assertNotIn("second solution", blocks[1].text)
        self.assertEqual(report["duplicates"], [1])

    def test_the_cut_is_a_readable_png(self):
        data = solutions_pdf([["1. Solution text often has fractions.", "2. Second solution."]])
        blocks, _ = solutions.extract_blocks(data)
        png = solutions.render_crop(data, blocks[1].segments)
        self.assertTrue(png.startswith(b"\x89PNG"))
        image = Image.open(io.BytesIO(png))
        self.assertGreater(image.width, 100)
        self.assertGreater(image.height, 20)

    def test_a_solution_that_continues_on_the_next_page_gets_one_cut_per_page(self):
        data = solutions_pdf([["1. First part of the solution."], ["Continued working here."]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1])
        self.assertEqual([segment["page"] for segment in blocks[1].segments], [1, 2])
        self.assertIn("Continued working", blocks[1].text)
        png = solutions.render_crop(data, blocks[1].segments)
        image = Image.open(io.BytesIO(png))
        # Two page strips stacked under each other.
        self.assertGreater(image.height, 60)

    def test_a_test_pdf_without_numbers_is_rejected_with_a_useful_message(self):
        data = solutions_pdf([["Solution: everything is here but unnumbered"]])
        with self.assertRaises(solutions.SolutionExtractionError) as caught:
            solutions.extract_blocks(data)
        self.assertIn("numbered", str(caught.exception))

    def test_headers_and_page_numbers_are_dropped_from_the_text(self):
        data = solutions_pdf([["1. Solution text.", "Page 2 of 9", "www.example.com"]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(blocks[1].text, "Solution text.")

    def test_a_solution_label_is_content_not_noise(self):
        data = solutions_pdf([["1. Question one solution.", "Solution: the working starts on its own line."]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertIn("Solution: the working", blocks[1].text)

    def test_a_non_pdf_is_refused(self):
        with self.assertRaises(solutions.SolutionExtractionError):
            solutions.extract_blocks(b"not a pdf")

    def test_oversized_input_is_refused_before_parsing(self):
        with self.assertRaises(solutions.SolutionExtractionError):
            solutions.extract_blocks(b"x" * (solutions.MAX_BYTES + 1))

    def test_stored_segments_round_trip_for_review(self):
        data = solutions_pdf([["1. First.", "2. Second."]])
        blocks, _ = solutions.extract_blocks(data)
        parsed = {str(number): block.text for number, block in blocks.items()}
        segments = {str(number): block.as_segments_json() for number, block in blocks.items()}
        rebuilt = solutions.blocks_from_record(parsed, segments)
        self.assertEqual(sorted(rebuilt), [1, 2])
        self.assertEqual(rebuilt[2].text, "Second.")
        self.assertTrue(rebuilt[2].segments)


class SolutionsCardLayoutTests(SimpleTestCase):
    """The printed card is the cut: nothing of a neighbour may be included."""

    def test_a_chip_above_the_heading_stays_inside_its_own_card(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            for top, number, chip in ((50, 1, "Time: 40 sec"), (160, 2, "Time: 35 sec")):
                page.draw_rect(fitz.Rect(40, top, 290, top + 90), color=(0.6, 0.6, 0.6),
                               fill=(0.97, 0.98, 0.99))
                page.insert_text((200, top + 14), chip, fontsize=8)
                page.insert_text((50, top + 26), f"{number}. The solution of question {number}.",
                                 fontsize=10)
                page.insert_text((50, top + 44), "Working continues on this line.", fontsize=10)
            data = doc.write()
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1, 2])
        first = blocks[1].segments[0]["box"]
        second = blocks[2].segments[0]["box"]
        self.assertAlmostEqual(first[1], 50, delta=3)
        self.assertAlmostEqual(first[3], 140, delta=3)
        self.assertLess(first[3], second[1] + 1, "the first card's cut reached into the second")
        self.assertIn("Working continues", blocks[1].text)
        self.assertNotIn("question 2", blocks[1].text)

    def test_working_text_never_starts_a_new_solution(self):
        data = solutions_pdf([[
            "1. Solve the ratio problem.",
            "1 : 1 is the ratio of the two parts.",
            "4) whereas B2 is paramagnetic in this state.",
            "12: net gain = 2 ATP per glucose.",
            "= 1.8 x 10-3 is the final value.",
            "2. The second solution.",
        ]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1, 2])
        for phrase in ("1 : 1 is", "whereas B2", "net gain", "1.8 x 10-3"):
            self.assertIn(phrase, blocks[1].text)
        self.assertLess(len(blocks[1].segments), 3)

    def test_an_answer_key_row_is_not_a_solution(self):
        data = solutions_pdf([[
            "1-(3), 2-(1), 3-(4), 4-(2)",
            "1. The worked solution of question one.",
        ]])
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1])
        self.assertIn("worked solution", blocks[1].text)

    def test_a_short_answer_listing_is_replaced_by_the_worked_solution(self):
        with fitz.open() as doc:
            first = doc.new_page(width=600, height=800)
            first.insert_text((40, 60), "1. Ans: (3)", fontsize=10)
            second = doc.new_page(width=600, height=800)
            second.insert_text((40, 60), "1. Ans: (3) 2.42 cm", fontsize=10)
            for index in range(6):
                second.insert_text((40, 80 + index * 16),
                                   f"Step {index + 1}: the observed reading and the zero error give "
                                   "the true reading after subtracting the correction.", fontsize=10)
            data = doc.write()
        report = {}
        blocks, _ = solutions.extract_blocks(data, report=report)
        self.assertEqual(sorted(blocks), [1])
        self.assertIn("true reading", blocks[1].text)
        self.assertEqual([segment["page"] for segment in blocks[1].segments], [2])
        self.assertEqual(report["duplicates"], [1])

    def test_a_page_frame_around_both_columns_is_not_one_card(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            # A frame that surrounds the whole solutions area must not become
            # the cut: it would hold both columns in one picture.
            page.draw_rect(fitz.Rect(30, 40, 570, 400), color=(0.8, 0.8, 0.8), width=1)
            for left, number in ((40, 1), (310, 2)):
                page.draw_rect(fitz.Rect(left, 60, left + 250, 200), color=(0.6, 0.6, 0.6),
                               fill=(0.97, 0.98, 0.99))
                page.insert_text((left + 10, 82), f"{number}. The solution of question {number}.",
                                 fontsize=10)
                page.insert_text((left + 10, 100), "Working continues here.", fontsize=10)
            data = doc.write()
        blocks, _ = solutions.extract_blocks(data)
        self.assertEqual(sorted(blocks), [1, 2])
        first = blocks[1].segments[0]["box"]
        second = blocks[2].segments[0]["box"]
        self.assertLess(first[2], 300, "the left cut swallowed the right column")
        self.assertGreater(second[0], 300)
        self.assertIn("question 1", blocks[1].text)
        self.assertNotIn("question 2", blocks[1].text)
