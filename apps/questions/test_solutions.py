"""Local solutions extraction: numbering, cleaning, and safe application."""
import fitz
from django.test import SimpleTestCase

from apps.questions import solutions


def solutions_pdf(blocks):
    """Build a synthetic solutions PDF: blocks = [(number, text)]."""
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        y = 60
        for number, text in blocks:
            if y > 740:
                page = doc.new_page(width=600, height=800)
                y = 60
            page.insert_text((40, y), f"{number}. {text}", fontsize=10)
            y += 26
        return doc.write()


class SolutionParsingTests(SimpleTestCase):
    def test_numbered_solutions_are_matched_to_their_question(self):
        data = solutions_pdf([(1, "Use the dimensions of force and velocity."),
                              (2, "Two plus three is five."),
                              (12, "Answer follows from the work-energy theorem.")])
        parsed, pages = solutions.extract(data)
        self.assertEqual(pages, 1)
        self.assertEqual(sorted(parsed), [1, 2, 12])
        self.assertIn("work-energy", parsed[12])

    def test_multi_line_solutions_keep_their_body(self):
        data = solutions_pdf([(1, "First line of the solution."), (2, "Second solution.")])
        parsed, _ = solutions.extract(data)
        self.assertIn("First line", parsed[1])

    def test_a_pdf_without_numbers_is_rejected_with_a_useful_message(self):
        data = solutions_pdf([("Solution", "everything is here but unnumbered")])
        with self.assertRaises(solutions.SolutionExtractionError):
            solutions.extract(data)

    def test_page_numbers_and_headers_are_stripped(self):
        text = "1. Solution text.\nPage 2 of 9\nwww.example.com\n\n2. Another.\n"
        parsed = solutions.parse_solutions([(1, text)])
        self.assertEqual(parsed[1], "Solution text.")
        self.assertNotIn("example.com", parsed[1])

    def test_a_non_pdf_is_refused(self):
        with self.assertRaises(solutions.SolutionExtractionError):
            solutions.extract(b"not a pdf")

    def test_oversized_input_is_refused_before_parsing(self):
        with self.assertRaises(solutions.SolutionExtractionError):
            solutions.extract(b"x" * (solutions.MAX_BYTES + 1))
