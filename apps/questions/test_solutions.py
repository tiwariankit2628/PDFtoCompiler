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
