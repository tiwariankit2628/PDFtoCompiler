"""Layout-aware extraction for digital, numbered question-paper PDFs.

This is deliberately conservative: PDF text is not a semantic document, and
reading order, mathematical layout and illustrations cannot always be inferred
reliably.  Ambiguities are returned as review issues rather than guessed away.
Scanned pages can use a local Tesseract text layer supplied by the caller;
all OCR and geometrical guesses remain subject to human review.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from statistics import median
from threading import Lock
import re
import unicodedata

import pymupdf as fitz

from .pdf_tables import borderless_table_from_pdf, repair_simple_superscripts, source_box, table_from_pdf
from .pdf_math import is_type3_font, reconstruct_option_fractions, inline_stacked_fractions, radical_overbars, math_residue
from .pdf_graphics import bounded_ink_candidate, scanned_graphic_candidates
from .pdf_options import recover_column_major_grid, reorder_wrapped_options
from .pdf_symbols import is_private_use, is_symbol_font, symbol_translation


PREFIXED_QUESTION = re.compile(
    r"^(?:(?:Q(?:uestion)?\.?\s*(?:No\.{1,2}\s*)?(\d+)[:.)]?)"
    r"|(?:प्रश्न\s*(\d+)[:.)]?)|(?:प्र\.\s*(\d+)[:.)]?))(?=\s|$|\([A-Ea-e]\))",
    re.IGNORECASE,
)
NUMBERED_QUESTION = re.compile(r"^([1-9१-९]\d{0,3})[.)](?=\s|$)")
# OCR can misread the initial Q of "Q. No. 2" as 0 or as the nearby
# question number. Accept only the explicit No. label and flag the inference.
OCR_DAMAGED_QNO = re.compile(
    r"^(?:[0O][.)]|[\[(]?\d{1,4}[.)])\s*No\.{1,2}\s*(\d{1,4})[:.)]?(?=\s|$|\([A-Ea-e]\))",
    re.IGNORECASE,
)
# Support common printed labels without treating decimal numbers or arbitrary
# parenthesised references in prose as answers. Parsing still requires an
# ordered sequence starting at A / 1.
OPTION_MARKER = re.compile(
    r"\((?P<paren>[A-Ea-e1-5कखगघङ१२३४५])\)"
    r"|\[(?P<bracket>[A-Ea-e1-5कखगघङ१२३४५])\]"
    r"|(?<!\S)(?P<dot>[A-Ea-e1-5१२३४५])\.(?=\s|$)"
    r"|(?<!\S)(?P<right>[A-Ea-e1-5१२३४५])\)(?=\s|$)"
)
OPTION_AT_START = re.compile(r"^\s*(?:\([A-Ea-e1-5कखगघङ१२३४५]\)|\[[A-Ea-e1-5कखगघङ१२३४५]\]|[A-Ea-e1-5१२३४५][.)](?=\s|$))")
FIGURE_REFERENCE = re.compile(
    r"\b(?:figure|diagram|illustration|graph|chart|plot|schematic)\b|\bas shown\b"
    r"|\b(?:shown|illustrated|depicted|plotted)\s+(?:below|above|alongside|here)\b|चित्र|आरेख|ग्राफ",
    re.IGNORECASE,
)
# Avoid automatically placing a visibly labelled answer/solution inside a
# source screenshot shown during a later test. Image-only keys can still be
# missed, so every crop must be reviewed before publishing.
ANSWER_OR_SOLUTION = re.compile(
    r"(?:^|\s)(?:ans(?:wer)?\.?|correct\s+answer|solution|explanation|उत्तर|सही\s*उत्तर)"
    r"\s*(?::|=|[-–—]|\s+is\s+(?:\([A-Ea-e1-5]\)|[A-Ea-e1-5](?=\s|[.,;:]|$))|\([A-Ea-e1-5]\))"
    r"|(?:^|\n)\s*(?:solutions?|explanations?)\s*(?:\n|$)",
    re.IGNORECASE,
)
MULTIPLE_CORRECT = re.compile(
    r"\b(?:one\s+or\s+more(?:\s+than\s+one)?|more\s+than\s+one|multiple)\b.{0,100}\b(?:correct|right|true)\b",
    re.IGNORECASE | re.DOTALL,
)
SINGLE_CORRECT = re.compile(
    r"\b(?:only|exactly)\s+one\b.{0,80}\b(?:correct|right|true)\b", re.IGNORECASE | re.DOTALL,
)
# Section cues need stronger evidence than a phrase in one question. A heading
# or instruction applying to a group can affect later questions, but text in an
# individual stem must not silently change the type of subsequent questions.
SECTION_HEADING = re.compile(
    r"^\s*(?:section|part)(?:\s*[:\-–—]\s*|\s+(?:[a-z]|\d{1,2}|[ivx]{1,5})(?=\s|[.):\-–—]|$)|\s*$)",
    re.IGNORECASE,
)
SECTION_SCOPE = re.compile(
    r"\b(?:each|all|these|following)\s+(?:of\s+the\s+)?questions?\b"
    r"|\bquestions?\s+(?:in|of)\s+(?:this|the)\s+section\b",
    re.IGNORECASE,
)
NUMERICAL_SECTION_TITLE = re.compile(
    r"^\s*(?:numerical|numeric|integer)(?:[-\s]+(?:answer|value|response))?[-\s]+(?:type|questions?|section)\b",
    re.IGNORECASE,
)
NUMERICAL_SECTION_CUE = re.compile(
    r"\b(?:numerical|numeric|integer)(?:[-\s]+(?:answer|value|response|type|entry|questions?))\b"
    r"|\b(?:answer|response|value)s?\s+(?:is|are|as|of)\s+(?:an?\s+)?(?:numerical|numeric|integer)\b",
    re.IGNORECASE,
)
SINGLE_SECTION_CUE = re.compile(r"\bsingle[-\s]+(?:correct|answer|choice)\b", re.IGNORECASE)
# Integer-value questions print a blank instead of choices. That blank is the
# only option-side evidence such a question can offer, so a layout pass that
# requires choices would drop a whole numerical section.
PRINTED_ANSWER_SLOT = re.compile(
    r"_{2,}|\b(?:numerical|numeric|integer)\s+value\b|\bnearest\s+integer\b"
    r"|\banswer\s+in\s+(?:integers?|degrees)\b",
    re.IGNORECASE,
)
# The printed answer box itself: "Numerical Value: [ ______ ] (Nearest Integer
# | +4 / -1)". It is a form field in the paper, not part of the question, so it
# is removed from the stem instead of being stored as text a student would read.
PRINTED_ANSWER_PROMPT = re.compile(
    r"^[ \t]*(?:(?:numerical|numeric|integer)\s+value\s*:?[ \t]*)?"
    r"\[[\s_]*\][ \t]*(?:\((?:[^()\n]*?(?:integer|nearest|mark|answer|only)[^()\n]*?)\))?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
# Only unmistakable, standalone section labels are separated from the previous
# question's *text*. Their original geometry and pixels are never cropped away.
# Other lines stay in the extracted question unless they explicitly scope an
# instruction to a group, and all separated boundaries require human review.
SECTION_BOUNDARY_HEADING = re.compile(
    r"^\s*(?:section|part)(?:\s+(?:[a-z]|\d{1,2}|[ivx]{1,5})(?=\s|[.():\-–—]|$))?"
    r"\s*[.():\-–—]?\s*(?:(?:single|multiple|numerical|numeric|integer|only\s+one|one\s+or\s+more|more\s+than\s+one)\b[^\n?]{0,160})?\s*$"
    r"|^\s*(?:numerical|numeric|integer)(?:[-\s]+(?:answer|value|response))?[-\s]+(?:type|questions?|section)\s*[:.\-–—]?\s*$",
    re.IGNORECASE,
)

TABLE_REFERENCE = re.compile(
    r"\b(?:match\s+(?:the\s+)?(?:list|column)|(?:list|column)[-\s]*[i1]+|table)\b"
    r"|तालिका|सारणी",
    re.IGNORECASE,
)


def _find_geometric_tables(page, **kwargs):
    """Use line/text geometry even if another library activated a layout model."""
    try:
        return page.find_tables(use_layout=False, **kwargs)
    except TypeError as exc:
        if not re.search(r"unexpected keyword argument [\"']use_layout[\"']", str(exc)):
            raise
        return page.find_tables(**kwargs)


# Older supported PyMuPDF versions use a module-global character buffer for
# Table.extract(). Capture table text immediately, before the next detection on
# this or another page overwrites that buffer. Our detector calls are serialized
# so concurrent extraction requests do not overwrite one another's buffer.
_TABLE_DETECTION_LOCK = Lock()


class _CapturedTable:
    def __init__(self, table):
        self._table = table
        try:
            if 1 <= table.row_count <= 100 and 2 <= table.col_count <= 20:
                self._data = table.extract()
            else:
                self._data = []  # outside the limits accepted by table_from_pdf
        except Exception:
            self._data = None

    def __getattr__(self, name):
        return getattr(self._table, name)

    def extract(self):
        if self._data is None:
            raise ValueError("Source table text could not be captured")
        return self._data


def _capture_geometric_tables(page, *, limit=100, **kwargs):
    with _TABLE_DETECTION_LOCK:
        tables = _find_geometric_tables(page, **kwargs).tables[:limit]
        return [_CapturedTable(table) for table in tables]


# A bare page number such as "[2]", "- 3 -" or "Page 4 of 9" (never a question label).
PAGE_FURNITURE = re.compile(r"^\W*(?:page\s*)?\d{1,4}\W*(?:(?:of|/)\s*\d{1,4}\W*)?$", re.IGNORECASE)


def _is_long_rule(drawing, page_rect):
    """True for a straight rule that spans a large part of the page."""
    items = drawing.get("items", [])
    box = drawing.get("rect")
    if not items or box is None:
        return False
    for item in items:
        if item[0] == "l":
            if abs(item[1].y - item[2].y) > 1.5 and abs(item[1].x - item[2].x) > 1.5:
                return False
        elif item[0] == "re":
            rect = fitz.Rect(item[1])
            if rect.height > 2 and rect.width > 2:
                return False
        else:
            return False
    box = fitz.Rect(box)
    if box.height > 2 and box.width > 2:
        return False
    return box.width > page_rect.width * 0.38 or box.height > page_rect.height * 0.25


def _is_large_thin_outline(drawing, page_rect):
    """Identify a thin page/column-sized border encoded as nested PDF paths.

    HTML-to-PDF renderers often draw a bottom rule as two almost identical
    filled rectangles. Treating its *bounding box* as filled artwork chains
    together every diagram on a page. Smaller boxes, including ordinary
    diagram and table cells, remain eligible for review.
    """
    items = drawing.get("items", [])
    if not drawing.get("even_odd") or len(items) != 2 or any(item[0] != "re" for item in items):
        return False
    rects = [fitz.Rect(item[1]) for item in items]
    outer = max(rects, key=lambda rect: rect.get_area())
    inner = min(rects, key=lambda rect: rect.get_area())
    if (not outer.contains(inner) or outer.width < page_rect.width * .30
            or outer.height < max(20, page_rect.height * .02)):
        return False
    edges = (inner.x0 - outer.x0, inner.y0 - outer.y0,
             outer.x1 - inner.x1, outer.y1 - inner.y1)
    return max(edges) <= 2.5


def _option_raw(match):
    return next((value for value in match.groupdict().values() if value), "")


def _option_style(raw):
    if raw in "12345१२३४५":
        return "numeric"
    if raw in "कखगघङ":
        return "hindi"
    return "letter"


def _normalize_option(raw):
    return dict(zip("12345१२३४५कखगघङ", "ABCDEABCDEABCDE")).get(raw, raw.upper())


def _compact(value):
    return re.sub(r"\s+", " ", value).strip()


def _ocr_line_text(spans):
    """Restore clearly separated OCR word spans when no space glyph was emitted.

    Tesseract can emit Hindi words as separate positioned spans but omit the
    whitespace between them. Insert a space only at a substantial source gap
    between word characters; never try to infer the characters themselves.
    """
    parts, previous = [], None
    def word_edge(char):
        return char.isalnum() or unicodedata.category(char).startswith("M")
    for span in spans:
        value = span.get("text", "")
        if not value:
            continue
        box = fitz.Rect(span["bbox"])
        if previous and not previous[0][-1].isspace() and not value[0].isspace():
            prev_value, prev_box = previous
            gap = box.x0 - prev_box.x1
            height = min(prev_box.height, box.height)
            if (word_edge(prev_value[-1]) and word_edge(value[0])
                    and gap > max(1.5, .15 * height)):
                parts.append(" ")
        parts.append(value)
        previous = (value, box)
    return "".join(parts).strip()


def _has_near_size_positioned_scripts(spans):
    """Flag adjacent raised/lowered glyphs that plain text can flatten.

    Some PDFs use sub/superscripts at 85% of body size, too large for the
    small-font heuristic. Their baseline and attachment to a larger span are
    evidence to show the original, not enough evidence to invent formatting.
    Very dense segments are flagged without a quadratic glyph comparison.
    """
    if len(spans) > 600:
        return True
    for script in spans:
        value = script.get("text", "").strip()
        if not re.fullmatch(r"[\w+−-]{1,8}", value, flags=re.UNICODE):
            continue
        origin, size = script.get("origin"), script.get("size", 0)
        if not origin or not size:
            continue
        box = fitz.Rect(script["bbox"])
        for base in spans:
            base_origin, base_size = base.get("origin"), base.get("size", 0)
            if not base_origin or not base_size or not base.get("text", "").strip():
                continue
            if not .55 <= size / base_size <= .94:
                continue
            delta = abs(origin[1] - base_origin[1])
            gap = box.x0 - fitz.Rect(base["bbox"]).x1
            if .18 * base_size <= delta <= .75 * base_size and -.3 * base_size <= gap <= .7 * base_size:
                return True
    return False


@dataclass
class Anchor:
    number: int
    page_index: int
    rect: fitz.Rect
    label: str
    prefixed: bool
    inferred: bool = False
    recovered: bool = False


@dataclass
class Segment:
    page_index: int
    rect: fitz.Rect
    text: str
    images: list = field(default_factory=list)
    has_crossing_image: bool = False
    has_complex_math: bool = False
    has_positioned_scripts: bool = False
    first_option_y: float = None


@dataclass(frozen=True)
class SectionBreak:
    """A source-backed horizontal break between independently flowing columns."""
    top: float
    bottom: float
    text: str
    inferred: bool = False


@dataclass
class LayoutQuestion:
    number: int
    page_number: int
    label: str
    segments: list = field(default_factory=list)
    text: str = ""
    options: list = field(default_factory=list)
    image: tuple = None  # (source page number, PNG bytes)
    issues: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    # Transient geometry for original table screenshots, not a database field.
    table_regions: list = field(default_factory=list)
    source_regions: list = field(default_factory=list)
    extra_figures: list = field(default_factory=list)
    primary_image_region: dict = field(default_factory=dict)
    needs_source: bool = False
    # Transient paper-section cues; never a database update to existing items.
    multiple_correct_section: bool = False
    numerical_section: bool = False
    single_correct_section: bool = False


def parse_options(text):
    """Find the last complete sequence of option labels in reading order.

    A matching question may itself contain a list labelled (A)-(D), followed by
    the actual (1)-(4) answers.  Prefer the last complete sequence rather than
    treating the list as the answers.  Parenthesized references *inside* prose
    are not ordinarily treated as labels.  Maths fragments can be positioned
    before a label by the PDF renderer, so a short formula prefix is permitted.
    """
    candidates = []
    offset = 0
    ambiguous = False
    for line in text.splitlines(keepends=True):
        accepted = []
        for match in OPTION_MARKER.finditer(line):
            raw = _option_raw(match)
            key = _normalize_option(raw)
            style = _option_style(raw)
            prefix = line[:match.start()].strip()
            if not accepted:
                if prefix and (len(prefix) > 30 or re.search(r"[A-Za-z]{3,}", prefix)):
                    continue
            else:
                # Do not confuse a trailing 'a.' in an answer with an option
                # marker when this line uses numeric labels such as (1), (2).
                if style != accepted[0][2] or key != chr(ord(accepted[-1][1]) + 1):
                    continue
                spacing = len(line[:match.start()]) - len(line[:match.start()].rstrip())
                if spacing < 2:
                    ambiguous = True
            accepted.append((match, key, style))
        candidates.extend((offset + m.start(), offset + m.end(), key, style) for m, key, style in accepted)
        offset += len(line)

    best = []
    for index, first in enumerate(candidates):
        if first[2] != "A":
            continue
        sequence = [first]
        expected = "B"
        for candidate in candidates[index + 1:]:
            if candidate[3] != first[3]:
                continue
            if candidate[2] == expected:
                sequence.append(candidate)
                expected = chr(ord(expected) + 1)
                if expected == "F":
                    break
            elif candidate[2] == "A":
                break
        # Among equally complete runs, the later one is usually the answer
        # list following a list of statements or a matching table.
        # Four or five labels are both complete runs. Prefer the later one
        # when a longer labelled statement/list precedes the actual answers.
        previous_score = (min(len(best), 4), best[0][0]) if best else (0, -1)
        if (min(len(sequence), 4), sequence[0][0]) > previous_score:
            best = sequence

    if not best:
        return _compact(text), [], None, ambiguous
    # Repeated labels inside the selected run may be nested statements rather
    # than additional answers. Do not silently imply that their boundaries are
    # certain, even if one A-D sequence could be assembled by skipping them.
    repeated = Counter(key for start, _, key, style in candidates
                       if best[0][0] <= start <= best[-1][0] and style == best[0][3])
    ambiguous = ambiguous or any(count > 1 for count in repeated.values())
    options = []
    for index, (_, end, key, _) in enumerate(best):
        next_start = best[index + 1][0] if index + 1 < len(best) else len(text)
        options.append({"key": key, "text": _compact(text[end:next_start])})
    return _compact(text[:best[0][0]]), options, best[0][0], ambiguous


class DigitalQuestionLayout:
    """Read numbered digital pages in column order and map embedded figures.

    The optional OCR text pages are local, temporary Tesseract results. Source
    crops always come from the original PDF, not the OCR rendering. The caller
    can use a basic fallback when question anchors are not sufficiently clear.
    """

    def __init__(self, doc, log, ocr_pages=None, unreadable_pages=None):
        self.doc = doc
        self.log = log
        # Keep the Page alive with each TextPage: PyMuPDF retains only a weak
        # parent reference. Keys are zero-based original page numbers.
        self.ocr_pages = ocr_pages or {}
        self.unreadable_pages = set(unreadable_pages or ())
        self.lines = []
        self.images = []
        self.raster_pages = set()
        self.prefixed = []
        self.numbered = []
        self.edge_counts = Counter()
        self.image_pages = {}
        self._tables_by_page = {}
        self._table_data_cache = {}
        self._drawings_by_page = {}
        self._vectors_by_page = {}
        self._decoration_signatures = None
        self._symbol_tables = {}
        # The legacy document-wide signal remains a fallback for continuation
        # pages. Per-page evidence prevents a multi-column page from slicing a
        # later full-width page in half.
        self.two_columns = False
        self.column_counts = {}
        self.mixed_column_pages = set()
        # A page can have separate sets of columns above and below a section
        # heading. These breaks are inferred from source geometry and numbering,
        # never from an expected total or invented question labels.
        self.section_breaks = {}
        # A heading printed across the gutter is one line but two column
        # clips. It ends the band above it and never becomes question text.
        self._full_width_cache = {}
        self.parallel_pages = set()
        self.parallel_primary = 0
        self._selected_anchors = []
        self.ignored_question_labels = False
        self._index_document()
        self._drop_wrapped_sentence_tails()

    def _drop_wrapped_sentence_tails(self):
        """Discard a label that only carries on the previous line's sentence.

        A stem like "... molecularity is always a positive integer (1, 2, or"
        wraps, and the following line begins "3) equal to the sum ...". Read as
        a line, that tail looks exactly like question 3 with a bracket
        delimiter sitting on the question margin. Accepting it is what makes an
        extractor report a repeated 3, jump back from 70 to 3, and merge the two
        real questions around it: the tail becomes an anchor between them, so
        neither gets its own option block.

        A printed label is followed by a capital letter, a digit or a symbol,
        and it continues the line directly above it, which left its sentence
        open mid-word. A stem that merely begins with a lowercase term ("13.
        pH-dependent ...", "5. mRNA ...") is kept unless a real continuation
        sits immediately above it.

        A formula broken across lines behaves the same way: "ratio (e5t \u2212" /
        "1) / sin(2t):" and "(A) Domain of sin\u22121(2x \u2212" / "3)" are the
        tail of the expression above, not question numbers.
        """
        terminators = (".", "?", "!", ":", ";", "\u0964")
        # An expression left hanging on the line above continues below it: a
        # formula broken before a minus sign ("(e5t −" / "1) / sin(2t)") or a
        # bracket ("(A) Domain of sin−1(2x −" / "3)") reads exactly like a
        # question number when the next line starts at the question margin.
        connectors = (",", "-", "\u2013", "\u2014", "(", "/", "=", "\u2212",
                      "\u00d7", "\u00f7", "\u00b1", "\u00b7", "^", "\u221a",
                      "\u2264", "\u2265", "\u2192")
        # A line that opens with one of these is finishing the expression above
        # it; no question stem begins with a closing bracket or an operator.
        continuation_starts = (")", "]", "}", "/", "\u2212", "-", "+", "=",
                               "\u00d7", "\u00f7", "\u00b7", "^", "\u221a", "%")

        def left_open(anchor):
            """True when the line above ends mid-sentence, not at its end."""
            previous = self._line_above(anchor)
            if previous is None:
                return False
            tail = previous.rstrip()
            if not tail or tail.endswith(terminators):
                return False
            # A sentence can only continue after a word, comma, dash or an open
            # bracket. Anything else (a running head, a caption, a figure label)
            # ends the region and the label below it is real.
            return tail[-1].islower() or tail.endswith(connectors)

        def label_body(anchor):
            source = next((text for text, box, _ in self.lines[anchor.page_index]
                           if box == anchor.rect), "")
            return source[len(anchor.label):].strip() if source.startswith(anchor.label) else ""

        # A question number never sits far above the paper's own last printed
        # number. That ceiling tells a wrapped value ("... maximum value is" /
        # "108.") apart from a real label that is simply printed on a line of
        # its own ("79." over its stem), which some papers do throughout.
        ceiling = max((anchor.number for anchor in self.numbered if label_body(anchor)), default=0)
        outlier = ceiling * 1.25

        for collection in (self.numbered, self.prefixed):
            kept = []
            for anchor in collection:
                body = label_body(anchor)
                if not body:
                    # A line that holds only the number is usually a wrapped
                    # value ("... the maximum possible value of a²b³c is" /
                    # "108."). Reading it as a label splits the real question in
                    # two and reports a jump 63 -> 108 -> 64. Keep it when the
                    # number is in the paper's own range: then it is a label
                    # printed above its stem.
                    if not left_open(anchor) or anchor.number <= outlier:
                        # A bare "3)" at the end of an open expression is the
                        # tail of that expression, not a number printed above
                        # its stem; those use a full stop.
                        if left_open(anchor) and anchor.label.rstrip().endswith(")"):
                            continue
                        kept.append(anchor)
                    continue
                if not left_open(anchor):
                    kept.append(anchor)
                    continue
                if body[0].isupper() or body[0].isdigit():
                    # A real stem after the label: "13. pH-dependent ..." or
                    # "12. 2 moles of ...".
                    kept.append(anchor)
                    continue
                if body[0].islower() or body[0] in continuation_starts:
                    # The tail of the sentence or formula printed above.
                    continue
                kept.append(anchor)
            collection[:] = kept

    def _line_above(self, anchor):
        """Return the line this label could continue, or ``None``.

        Only the line physically touching the label counts. A running head or
        footer sits several points higher and is never the sentence being
        continued, and the page-edge zones are excluded for the same reason.
        """
        page = self.doc[anchor.page_index]
        width = max(page.rect.width, 1)
        height = max(page.rect.height, 1)
        closest = anchor.rect.y0 - max(6.0, anchor.rect.height * 0.75)
        best = None
        for text, rect, _ in self.lines[anchor.page_index]:
            if rect.y1 > anchor.rect.y0 + 2 or rect.y1 < closest:
                continue
            if rect.y0 < height * 0.09 or rect.y1 > height * 0.87:
                continue
            if abs(rect.x0 - anchor.rect.x0) > width * 0.30:
                continue
            # Two columns print lines at the same height; the line continuing
            # this label is the one printed at the same horizontal position,
            # and only then the one closest above it.
            key = (abs(rect.x0 - anchor.rect.x0) > 12, -rect.y0)
            if best is None or key < best[0]:
                best = (key, text, rect)
        return best[1] if best else None

    def _index_document(self):
        for page_index, page in enumerate(self.doc):
            page_lines = []
            page_edge_keys = set()
            if page_index in self.ocr_pages:
                ocr_page, textpage = self.ocr_pages[page_index]
                blocks = ocr_page.get_text("dict", textpage=textpage)["blocks"]
            else:
                blocks = page.get_text("dict")["blocks"]
            symbol_chars, other_chars = set(), set()
            for block in blocks:
                if block["type"] != 0:
                    continue
                for line in block["lines"]:
                    for span in line["spans"]:
                        private = {char for char in span["text"] if is_private_use(char)}
                        if private:
                            (symbol_chars if is_symbol_font(span.get("font")) else other_chars).update(private)
                    text = (_ocr_line_text(line["spans"]) if page_index in self.ocr_pages
                            else "".join(span["text"] for span in line["spans"]).strip())
                    if not text:
                        continue
                    rect = fitz.Rect(line["bbox"])
                    page_lines.append((text, rect, line["spans"]))
                    match = PREFIXED_QUESTION.match(text)
                    inferred = False
                    if not match and page_index in self.ocr_pages:
                        match = OCR_DAMAGED_QNO.match(text)
                        inferred = bool(match)
                    if match:
                        number = int(next(group for group in match.groups() if group))
                        if number > 0:
                            self.prefixed.append(Anchor(number, page_index, rect, match.group(0), True, inferred))
                    else:
                        match = NUMBERED_QUESTION.match(text)
                        if match:
                            self.numbered.append(Anchor(int(match.group(1)), page_index, rect, match.group(0), False))
                    if rect.y0 < page.rect.height * 0.09 or rect.y0 > page.rect.height * 0.87:
                        page_edge_keys.add(self._edge_key(page, text, rect))
            self.edge_counts.update(page_edge_keys)
            self.lines.append(page_lines)
            # Only characters used exclusively by a Symbol font on this page are
            # translated; other fonts reuse the private-use range differently.
            if page_index not in self.ocr_pages:
                self._symbol_tables[page_index] = symbol_translation(symbol_chars - other_chars)
            page_images = page.get_image_info(xrefs=True)
            self.images.append(page_images)
            # A full-page raster may already have an invisible OCR text layer.
            # Keep that text, but inspect ink regions rather than attaching the
            # entire scanned page as one question image.
            if any((fitz.Rect(image["bbox"]) & page.rect).get_area() > page.rect.get_area() * .80
                   for image in page_images):
                self.raster_pages.add(page_index)
            for image in page_images:
                signature = image.get("digest") or image.get("xref")
                if signature:
                    self.image_pages.setdefault(signature, set()).add(page_index)

        # Questions printed at the left margin of each half are stronger
        # evidence of two columns than arbitrary words/formula fragments.
        left = [a for a in self.prefixed if a.rect.x0 / self.doc[a.page_index].rect.width < 0.30]
        right = [a for a in self.prefixed if 0.45 <= a.rect.x0 / self.doc[a.page_index].rect.width < 0.75]
        self.two_columns = bool(left and right and len(left) + len(right) >= 3)
        self._refresh_columns()

    def _detect_parallel_pages(self):
        """Detect two aligned versions of the same numbered items.

        Repeated, vertically corresponding labels are different evidence from
        newspaper-style columns with increasing numbers. Choose the more
        readable text layer as the primary one and preserve the other original
        language as a reviewable source crop. This is not a translation.
        """
        page_pairs = {}
        for page_index, page in enumerate(self.doc):
            anchors = [a for a in self.prefixed + self.numbered if a.page_index == page_index]
            groups = []
            for column in (0, 1):
                possible = [a for a in anchors if column * .5 <= a.rect.x0 / page.rect.width < column * .5 + .30]
                if not possible:
                    groups = []
                    break
                margin = min(a.rect.x0 / page.rect.width - column * .5 for a in possible)
                groups.append([a for a in possible if abs(a.rect.x0 / page.rect.width - column * .5 - margin) <= .025])
            if len(groups) != 2:
                continue
            pairs = []
            for left in groups[0]:
                matches = [right for right in groups[1] if right.number == left.number]
                if matches:
                    right = min(matches, key=lambda item: abs(item.rect.y0 - left.rect.y0))
                    if abs(right.rect.y0 - left.rect.y0) <= max(50, page.rect.height * .08):
                        pairs.append((left, right))
            unique = {left.number: (left, right) for left, right in pairs}
            if unique:
                page_pairs[page_index] = list(unique.values())
        strong = {index for index, pairs in page_pairs.items()
                  if len(pairs) >= 3 and max(left.rect.y0 for left, _ in pairs) -
                  min(left.rect.y0 for left, _ in pairs) >= 70}
        pages = set(strong)
        # A page with only one or two long questions can inherit the pattern
        # from a neighbouring, strongly evidenced bilingual page.
        pages.update(index for index in page_pairs if any(abs(index - near) == 1 for near in strong))
        for index in range(1, len(self.doc) - 1):
            if index not in page_pairs and index - 1 in strong and index + 1 in strong:
                if not any(a.page_index == index for a in self.prefixed + self.numbered):
                    pages.add(index)
        scores = [0, 0]
        for index in pages:
            width = self.doc[index].rect.width
            for column in (0, 1):
                text = " ".join(value for value, box, _ in self.lines[index]
                                if column * .5 <= (box.x0 + box.x1) / (2 * width) < (column + 1) * .5)
                common = len(re.findall(r"\b(?:the|which|following|with|for|from|are|and|is|of|to|be|this|that|what|one|correct)\b", text, re.I))
                words = sum(len(word) for word in re.findall(r"\b[A-Za-z]{3,}\b", text))
                devanagari = sum("\u0900" <= char <= "\u097f" for char in text)
                broken = sum(text.count(char) for char in "{}$`~\\§")
                scores[column] += common * 8 + words + devanagari - broken * 4
        self.parallel_pages = pages
        self.parallel_primary = 1 if scores[1] > scores[0] else 0

    def _question_text_after(self, anchor, following=None):
        """The printed text that belongs to ``anchor`` in its own column."""
        page_index = anchor.page_index
        x0, x1 = self._column_bounds(page_index, self._column_of(anchor))
        if following is not None and following.page_index == page_index:
            bottom = following.rect.y0 - 5
        else:
            bottom = self.doc[page_index].rect.height
        rect = fitz.Rect(x0, max(0.0, anchor.rect.y0 - 5), x1, bottom)
        if rect.y1 <= rect.y0:
            return ""
        text = self._text_in_rect(page_index, rect)
        return re.sub(r"(?<!\w)" + re.escape(anchor.label.strip()) + r"(?!\d)", "", text, count=1)

    def _anchor_line(self, anchor):
        return next((text for text, box, _ in self.lines[anchor.page_index]
                     if box == anchor.rect), "")

    def _continues_question(self, question, page_index, rect) -> bool:
        """True when ``rect`` can still belong to ``question``.

        A question only continues inside its own column: its text lines begin at
        that column's left margin. A full-width panel printed across the page
        (the instruction block above the first question, a running head) is
        clipped into a column with its lines starting far to the left of it, so
        such a region is page furniture and is never stitched under a question.
        """
        if not question.segments:
            return True
        margin = rect.x0
        boxes = [box for text, box, _ in self.lines[page_index]
                 if text.strip() and box.intersects(rect) and box.y1 > rect.y0 and box.y0 < rect.y1]
        if not boxes:
            # Blank space adds nothing to a finished question. Only artwork —
            # a figure that belongs to it — keeps the continuation.
            return self._region_has_artwork(page_index, rect)
        inside = sum(1 for box in boxes if box.x0 >= margin - 3)
        return inside * 2 >= len(boxes)

    def _region_has_artwork(self, page_index, rect) -> bool:
        """True when a text-free region still holds a figure of its own."""
        for image in self.images[page_index]:
            if fitz.Rect(image["bbox"]).intersects(rect) and not self._decorative_image(page_index, image):
                return True
        for drawing in self._content_drawings(page_index):
            box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
            if box.intersects(rect) and box.get_area() >= 400:
                return True
        return False

    def _is_header_band(self, page_index, top, bottom):
        """True for a thin strip that only repeats the page's running head."""
        if bottom - top >= self._text_unit(page_index) * .85:
            return False
        height = self.doc[page_index].rect.height
        return top < height * .06 or bottom > height * .94

    def _prefer_question_margin(self, anchors):
        """Prefer a page's own question margin over an inset instruction label.

        A cover page numbers its instruction paragraphs ("1." "2." "3." "4.")
        slightly inset from the question margin, and one of those labels can win
        the anchor selection over the paper's own question 4. Such a label is
        dropped only when another candidate on the same page prints the same
        number at that column's outer question margin.
        """
        outer = {}
        for candidate in self.numbered:
            key = (candidate.page_index, self._column_of(candidate))
            outer[key] = min(outer.get(key, candidate.rect.x0), candidate.rect.x0)
        rivals = {}
        for candidate in self.numbered:
            rivals.setdefault((candidate.page_index, candidate.number), []).append(candidate)
        kept = []
        for anchor in anchors:
            margin = outer.get((anchor.page_index, self._column_of(anchor)))
            if margin is not None and abs(anchor.rect.x0 - margin) > 1.5:
                same_number = [other for other in rivals.get((anchor.page_index, anchor.number), [])
                               if other is not anchor and abs(other.rect.x0 - margin) <= 1.5]
                if same_number:
                    continue  # an inset label; the real question has this number
            kept.append(anchor)
        return kept

    def _recover_numbered_questions(self, anchors):
        """Restore real numbered questions the cover's instructions pushed out.

        When a paper opens with a numbered instruction list, the margin-group
        scoring can select those instruction numbers and drop the paper's own
        first questions at a slightly tighter margin. A recovered anchor must
        sit on the page's own question margin, print a stem next to its label,
        fill a number that no selected anchor owns, and be followed by printed
        answer choices. Nothing is invented.
        """
        if not anchors:
            return anchors
        present = {anchor.number for anchor in anchors}
        by_page: dict[int, list] = {}
        for anchor in anchors:
            by_page.setdefault(anchor.page_index, []).append(anchor)
        recovered = []
        # Two columns can print two different questions at the same height.
        taken = {(anchor.page_index, round(anchor.rect.x0, 1), round(anchor.rect.y0, 1))
                 for anchor in anchors}
        for candidate in sorted(self.numbered, key=self._anchor_order):
            key = (candidate.page_index, round(candidate.rect.x0, 1), round(candidate.rect.y0, 1))
            if key in taken or candidate.number in present:
                continue
            page_anchors = by_page.get(candidate.page_index) or []
            if not page_anchors:
                continue
            column = self._column_of(candidate)
            same_column = [anchor.rect.x0 for anchor in page_anchors
                           if self._column_of(anchor) == column]
            if not same_column:
                # Every anchor of this column was dropped (a cover panel owned
                # its numbers): read the margin from the printed candidates.
                same_column = [other.rect.x0 for other in self.numbered
                               if other.page_index == candidate.page_index
                               and self._column_of(other) == column]
            if not same_column:
                continue
            # Questions start at the outer margin of their column; numbered
            # instructions are inset from it.
            margin = min(same_column)
            if abs(candidate.rect.x0 - margin) > 1.5:
                continue
            line = self._anchor_line(candidate)
            body = line[len(candidate.label):].strip() if line.startswith(candidate.label) else line.strip()
            if len(body) < 25:
                continue
            ordered = sorted(page_anchors + recovered, key=self._anchor_order)
            # Only the same column continues below this candidate; a question in
            # the other column can start at exactly the same height.
            following = next((anchor for anchor in ordered
                              if anchor.page_index == candidate.page_index
                              and self._column_of(anchor) == column
                              and self._anchor_order(anchor) > self._anchor_order(candidate)), None)
            if len(parse_options(self._question_text_after(candidate, following))[1]) < 2:
                continue
            recovered.append(candidate)
            present.add(candidate.number)
            taken.add(key)
        return anchors + recovered

    def _recover_gap_questions(self, anchors):
        """Restore printed question numbers that the margin scoring dropped.

        A whole section can lose the margin vote: integer-value questions print
        a blank instead of choices, so a page whose other column carries full
        MCQs has one group with confirmed answers and one without. Dropping
        those labels is the worst possible outcome - the numbers then appear to
        jump and the missing questions' text is attached to the previous item.

        A label is restored only when all of it is printed evidence: it sits on
        its column's question margin, its own stem reads like a question (with
        choices or a printed answer blank), and its number fits between the
        chosen neighbours or continues the sequence by exactly one. Nothing is
        inferred from gaps alone.
        """
        if not anchors:
            return anchors
        present = {anchor.number for anchor in anchors}
        ordered = sorted(anchors, key=self._anchor_order)
        margins = {}
        for anchor in anchors:
            key = (anchor.page_index, self._column_of(anchor))
            margins[key] = min(margins.get(key, anchor.rect.x0), anchor.rect.x0)
        recovered = []

        def following_in_column(candidate, chosen):
            column = self._column_of(candidate)
            later = [anchor for anchor in chosen
                     if anchor.page_index == candidate.page_index
                     and self._column_of(anchor) == column
                     and self._anchor_order(anchor) > self._anchor_order(candidate)]
            return min(later, key=self._anchor_order) if later else None

        for candidate in sorted(self.numbered, key=self._anchor_order):
            if candidate.number in present or not self._is_primary_anchor(candidate):
                continue
            column = self._column_of(candidate)
            margin = margins.get((candidate.page_index, column))
            if margin is None:
                same = [other.rect.x0 for other in self.numbered
                        if other.page_index == candidate.page_index
                        and self._column_of(other) == column]
                margin = min(same) if same else None
            if margin is None or abs(candidate.rect.x0 - margin) > 1.5:
                continue
            chosen = ordered + recovered
            text = self._question_text_after(candidate, following_in_column(candidate, chosen))
            has_choices = len(parse_options(text)[1]) >= 2
            has_slot = bool(PRINTED_ANSWER_SLOT.search(text))
            # A stem can open with a short fragment ("72. If I = ∫−2") and wrap
            # the rest onto following lines, so the first line's length is not
            # evidence against the label. Printed choices or an answer slot are.
            if not has_choices and not has_slot:
                continue
            order = self._anchor_order(candidate)
            before = [anchor for anchor in chosen if self._anchor_order(anchor) < order]
            after = [anchor for anchor in chosen if self._anchor_order(anchor) > order]
            previous = max(before, key=self._anchor_order) if before else None
            following = min(after, key=self._anchor_order) if after else None
            if previous is not None and candidate.number <= previous.number:
                continue
            if following is not None and candidate.number >= following.number:
                continue
            if following is not None and previous is None and candidate.number + 1 != following.number:
                continue
            if following is None:
                tail = previous or (recovered[-1] if recovered else ordered[-1])
                if candidate.number != tail.number + 1:
                    continue
            candidate.recovered = True
            recovered.append(candidate)
            present.add(candidate.number)
        return anchors + recovered

    def _is_primary_anchor(self, anchor):
        if anchor.page_index not in self.parallel_pages:
            return True
        width = self.doc[anchor.page_index].rect.width
        return int(anchor.rect.x0 >= width / 2) == self.parallel_primary

    def _reading_columns(self, page_index):
        if page_index in self.parallel_pages:
            return (self.parallel_primary,)
        return range(self._columns_on(page_index))

    def _column_anchor_groups(self, page_index, candidates, count):
        """Find comparable outer question margins, excluding inset labels.

        In particular, numbered instructions just inside a question margin
        must not be mixed with the question sequence when deciding columns.
        This is evidence for a layout, not the final selection of questions.
        """
        width = self.doc[page_index].rect.width
        groups = [[] for _ in range(count)]
        for anchor in candidates:
            position = anchor.rect.x0 / width
            column = min(count - 1, max(0, int(position * count)))
            groups[column].append((position - column / count, anchor))
        if any(not group for group in groups):
            return []
        clustered = []
        for group in groups:
            margin = min(position for position, _ in group)
            clustered.append([(position, anchor) for position, anchor in group
                              if abs(position - margin) <= .015])
        margins = [median(position for position, _ in group) for group in clustered]
        return clustered if max(margins) - min(margins) <= .055 else []

    def _infer_section_breaks(self, page_index, count, groups):
        """Find a section heading only when it improves the printed order.

        A real section can end halfway down every column, then start new
        columns below its heading. A heading in a single question must not
        reorder an otherwise sequential page. Both sides of a proposed break
        need question margins in multiple columns, a clear horizontal gap,
        and a better sequence in band-then-column order. No missing labels or
        answers are supplied by this heuristic.
        """
        page = self.doc[page_index]
        anchors = [anchor for group in groups for _, anchor in group]
        if count < 2 or len(anchors) < 4:
            return []

        def column(anchor):
            return min(count - 1, max(0, int(anchor.rect.x0 / page.rect.width * count)))

        def score(breaks):
            ordered = sorted(anchors, key=lambda a: (
                sum(a.rect.y0 >= item.bottom for item in breaks), column(a), a.rect.y0))
            differences = [right.number - left.number for left, right in zip(ordered, ordered[1:])]
            backwards = sum(value <= 0 for value in differences)
            distance = sum(0 if value == 1 else min(value - 1, 10) if value > 1
                           else 10 + min(1 - value, 10) for value in differences)
            return backwards, distance

        candidates = []
        for text, box, _ in self.lines[page_index]:
            text = text.strip()
            if (len(text) > 160 or "?" in text or not
                    (SECTION_HEADING.match(text) or NUMERICAL_SECTION_TITLE.match(text))):
                continue
            # Coloured heading bars can be taller than their text. Exclude the
            # entire original bar, but not unrelated question or figure ink.
            top, bottom = box.y0, box.y1
            bars = []
            for drawing in self._page_drawings(page_index):
                rect = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
                if (drawing.get("fill") is not None and rect.contains(box)
                        and rect.width >= page.rect.width * .35
                        and rect.height <= max(45, box.height * 4)):
                    bars.append(rect)
                    top, bottom = min(top, rect.y0), max(bottom, rect.y1)
            heading_lines = [(value, line) for value, line, _ in self.lines[page_index]
                             if line == box or any(bar.contains(line) for bar in bars)]
            if any(line.y0 < bottom + .5 and line.y1 > top - .5
                   and not any(line == known for _, known in heading_lines)
                   for _, line, _ in self.lines[page_index]):
                continue
            if any(fitz.Rect(image["bbox"]).y0 < bottom and fitz.Rect(image["bbox"]).y1 > top
                   and fitz.Rect(image["bbox"]).get_area() < page.rect.get_area() * .8
                   and not self._decorative_image(page_index, image)
                   for image in self.images[page_index]):
                continue
            # A vector illustration crossing this band is not an empty gap.
            # Ignore the heading's own background and ordinary long rules, but
            # do not silently cut an unrelated graph or table in half.
            crossing_drawing = False
            for drawing in self._content_drawings(page_index):
                rect = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
                if (any(rect == bar for bar in bars) or _is_large_thin_outline(drawing, page.rect)
                        or (_is_long_rule(drawing, page.rect) and rect.width > rect.height)):
                    continue
                if (rect.y0 < bottom and rect.y1 > top and (rect.width >= 3 or rect.height >= 3)):
                    crossing_drawing = True
                    break
            if crossing_drawing:
                continue
            value = " ".join(part for part, _ in sorted(heading_lines, key=lambda row: (row[1].y0, row[1].x0)))
            candidates.append(SectionBreak(max(0, top - 1), min(page.rect.height, bottom + 1), value))

        breaks = []
        for candidate in sorted(candidates, key=lambda item: item.top):
            if any(not (candidate.bottom < item.top or candidate.top > item.bottom) for item in breaks):
                continue
            earlier = max((item.bottom for item in breaks if item.bottom <= candidate.top), default=0)
            later = min((item.top for item in breaks if item.top >= candidate.bottom), default=page.rect.height)
            above = [a for a in anchors if earlier <= a.rect.y0 < candidate.top]
            below = [a for a in anchors if candidate.bottom <= a.rect.y0 < later]
            if len({column(a) for a in above}) < 2 or len({column(a) for a in below}) < 2:
                continue
            proposed = sorted(breaks + [candidate], key=lambda item: item.top)
            if score(proposed) < score(breaks):
                breaks = proposed

        # Some papers restart the columns without printing a heading. Only
        # infer such a break on digital pages when all source ink leaves a
        # sizeable common horizontal gap AND the resulting entire sequence is
        # consecutive. OCR/raster pages can have invisible-to-text diagrams,
        # so a text gap there is not safe evidence of empty space.
        if score(breaks) != (0, 0) and page_index not in self.ocr_pages and page_index not in self.raster_pages:
            ink = [(max(0, box.y0), min(page.rect.height, box.y1))
                   for _, box, _ in self.lines[page_index] if box.height > 0]
            for image in self.images[page_index]:
                box = fitz.Rect(image["bbox"]) & page.rect
                if not box.is_empty and not self._decorative_image(page_index, image):
                    ink.append((box.y0, box.y1))
            for drawing in self._content_drawings(page_index):
                box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0))) & page.rect
                if (_is_large_thin_outline(drawing, page.rect)
                        or (_is_long_rule(drawing, page.rect) and box.width > box.height)):
                    continue
                # A vertical line has an empty-area rectangle but can be a
                # graph axis crossing an otherwise empty-looking band.
                if box.y1 > box.y0:
                    ink.append((box.y0, box.y1))
            merged = []
            for start, end in sorted(ink):
                if end <= start:
                    continue
                if merged and start <= merged[-1][1] + .5:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            minimum_gap = max(10, self._text_unit(page_index))
            gaps = sorted(((right[0] - left[1], (left[1] + right[0]) / 2)
                           for left, right in zip(merged, merged[1:])
                           if right[0] - left[1] >= minimum_gap), reverse=True)
            for _, y in gaps:
                if any(item.top <= y <= item.bottom for item in breaks):
                    continue
                earlier = max((item.bottom for item in breaks if item.bottom <= y), default=0)
                later = min((item.top for item in breaks if item.top >= y), default=page.rect.height)
                above = [a for a in anchors if earlier <= a.rect.y0 < y]
                below = [a for a in anchors if y <= a.rect.y0 < later]
                if len({column(a) for a in above}) < 2 or len({column(a) for a in below}) < 2:
                    continue
                candidate = SectionBreak(y, y, "", inferred=True)
                proposed = sorted(breaks + [candidate], key=lambda item: item.top)
                if score(proposed) == (0, 0):
                    breaks = proposed
                    break
        return breaks

    def _refresh_columns(self):
        """Infer per-page columns and evidence-backed horizontal section bands."""
        self._detect_parallel_pages()
        signals, first_question_y, groups_by_page = {}, {}, {}
        for page_index, page in enumerate(self.doc):
            prefixed = [a for a in self.prefixed if a.page_index == page_index]
            numbered = [a for a in self.numbered if a.page_index == page_index]
            candidates = prefixed if prefixed else numbered
            first_question_y[page_index] = min((a.rect.y0 for a in candidates), default=0)
            if page_index in self.parallel_pages:
                signals[page_index] = 2
                continue
            for count in (3, 2):
                groups = self._column_anchor_groups(page_index, candidates, count)
                if not groups:
                    continue
                if not prefixed and sum(len(group) for group in groups) < count + 1:
                    continue  # a question and side-by-side numeric choices
                ordinary_order = not any(max(a.number for _, a in left) >= min(a.number for _, a in right)
                                         for left, right in zip(groups, groups[1:]))
                if not ordinary_order and not self._infer_section_breaks(page_index, count, groups):
                    continue
                signals[page_index] = count
                groups_by_page[page_index] = groups
                first_question_y[page_index] = min(a.rect.y0 for group in groups for _, a in group)
                break
        spanning = {}
        for page_index, page in enumerate(self.doc):
            width = page.rect.width
            first_y = first_question_y[page_index]
            spanning[page_index] = sum(
                1 for value, box, _ in self.lines[page_index]
                if box.y0 >= first_y - 2 and box.y0 < page.rect.height * .87
                and box.x0 < width * .30 and box.x1 > width * .58
                and not self.edge_counts[self._edge_key(page, value, box)] >= max(2, int(len(self.doc) * .15))
            )
        multi = Counter(count for count in signals.values() if count > 1)
        if multi:
            default = max(multi, key=lambda count: (multi[count], count == 2 and self.two_columns, count))
        else:
            default = 2 if self.two_columns else 1
        self.column_counts = {}
        self.mixed_column_pages = set()
        self.section_breaks = {}
        for page_index in range(len(self.doc)):
            if page_index in signals:
                self.column_counts[page_index] = signals[page_index]
                if spanning[page_index] and page_index not in self.parallel_pages:
                    self.mixed_column_pages.add(page_index)
            elif spanning[page_index] >= 2:
                self.column_counts[page_index] = 1
            else:
                self.column_counts[page_index] = default
            count = self.column_counts[page_index]
            if count > 1 and page_index not in self.parallel_pages:
                candidates = [a for a in self.prefixed if a.page_index == page_index]
                candidates = candidates or [a for a in self.numbered if a.page_index == page_index]
                groups = groups_by_page.get(page_index) or self._column_anchor_groups(page_index, candidates, count)
                if groups:
                    breaks = self._infer_section_breaks(page_index, count, groups)
                    if breaks:
                        self.section_breaks[page_index] = breaks

    def _columns_on(self, page_index):
        return self.column_counts.get(page_index, 2 if self.two_columns else 1)

    def _column_of(self, anchor):
        count = self._columns_on(anchor.page_index)
        width = self.doc[anchor.page_index].rect.width
        return min(count - 1, max(0, int(anchor.rect.x0 / width * count)))

    def _column_bounds(self, page_index, column):
        count = self._columns_on(page_index)
        width = self.doc[page_index].rect.width
        return width * column / count, width * (column + 1) / count

    def _full_width_lines(self, page_index):
        """Text lines printed right across the column gutter.

        A section heading or a full-width instruction is one printed line, but a
        column clip keeps only the words on its own side. Both halves then read
        as if they continued the question above and the choices below - on this
        paper "SECTION B — Numerical Value" became part of option C and
        "Questions (All 5 Compulsory …" part of option D. Such a line is a
        horizontal boundary: the content above and below it is read separately.
        """
        cached = self._full_width_cache.get(page_index)
        if cached is not None:
            return cached
        rows = []
        count = self._columns_on(page_index)
        if count > 1:
            width = self.doc[page_index].rect.width
            for text, box, _ in self.lines[page_index]:
                # Only an unmistakable whole-line heading is a boundary. A wide
                # instruction paragraph is left to the existing furniture and
                # continuation checks, which already trim it.
                if not SECTION_BOUNDARY_HEADING.fullmatch(text.strip()):
                    continue
                for column in range(1, count):
                    edge = width * column / count
                    if box.x0 < edge - 20 and box.x1 > edge + 20:
                        rows.append((box.y0, box.y1))
                        break
        self._full_width_cache[page_index] = rows
        return rows

    def _page_bands(self, page_index):
        """Return top/bottom and the preceding section heading for each band."""
        cuts = [(item.top, item.bottom, item) for item in self.section_breaks.get(page_index, [])]
        cuts.extend((top, bottom, None) for top, bottom in self._full_width_lines(page_index))
        cuts.sort(key=lambda cut: cut[0])
        result, top, heading = [], 0.0, None
        for cut_top, cut_bottom, item in cuts:
            if cut_top < top:
                # Boundaries overlap: keep the wider one instead of inventing
                # a negative-height band.
                top = max(top, cut_bottom)
                continue
            result.append((top, cut_top, heading))
            top, heading = cut_bottom, item
        result.append((top, self.doc[page_index].rect.height, heading))
        return result

    def _anchor_order(self, anchor):
        band = sum(anchor.rect.y0 >= boundary.bottom
                   for boundary in self.section_breaks.get(anchor.page_index, []))
        return anchor.page_index, band, self._column_of(anchor), anchor.rect.y0

    def _content_end_in_region(self, page_index, rect):
        """The last pixel of printed content in a region, not the region's edge.

        A column's final question ended at the column bottom, so the crop kept a
        large blank strip (and any band below it). A figure that follows the
        text closely still belongs to the question and is kept.
        """
        last_text = rect.y0
        for text, box, _ in self.lines[page_index]:
            if not text.strip() or box.y1 <= rect.y0 or box.y0 >= rect.y1:
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            last_text = max(last_text, box.y1)
        end = last_text
        limit = last_text + 90  # a figure directly under the text is still its own
        for image in self.images[page_index]:
            box = fitz.Rect(image["bbox"])
            if box.is_empty or box.y1 <= rect.y0 or box.y0 >= rect.y1:
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            if box.y0 <= limit:
                end = max(end, box.y1)
        for drawing in self._content_drawings(page_index):
            box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
            if box.is_empty or box.y1 <= rect.y0 or box.y0 >= rect.y1:
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            if box.y0 <= limit:
                end = max(end, box.y1)
        if end <= rect.y0:
            return rect.y1
        return min(rect.y1, end + 4)

    def _trim_trailing_furniture(self, page_index, rect):
        """End a column before page furniture that is not part of its question.

        Coaching papers print a full-width panel (difficulty band, total marks,
        "F1" code, standing instructions) below the columns. It is not repeated
        on every page, so the running-head rules cannot see it, and a question
        that ends the column used to swallow it — the crop then showed the
        question with a slab of clipped instructions underneath.

        Such a panel is wider than the column it overlaps: its text runs past
        the column edge and is cut by the crop. When that overflow is the last
        thing in the region, the region ends above it.
        """
        page = self.doc[page_index]
        edge = 6.0  # justified text can end a hair past the boundary
        items = []
        for text, box, _ in self.lines[page_index]:
            if box.y1 <= rect.y0 + 1 or box.y0 >= rect.y1 - 1 or not text.strip():
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue  # another column, not this one
            if box.x0 < rect.x0 - edge or box.x1 > rect.x1 + edge:
                items.append((box.y0, box.y1, box.x0, box.x1))
        for drawing in self._content_drawings(page_index):
            box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
            if box.is_empty or box.y1 <= rect.y0 + 1 or box.y0 >= rect.y1 - 1:
                continue
            if min(box.width, box.height) < 12:
                continue  # a rule or a dot, not a panel
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue  # a panel in another column
            if box.x0 < rect.x0 - edge or box.x1 > rect.x1 + edge:
                items.append((box.y0, box.y1, box.x0, box.x1))
        if not items:
            return rect.y1
        items.sort()
        run = []
        for item in reversed(items):
            if run and run[-1][0] - item[1] > 18:
                break
            run.append(item)
        run.reverse()
        top = run[0][0]
        bottom = run[-1][1]
        if top < rect.y0 + 40:
            return rect.y1  # furniture at the top of the region: not this rule
        widest = max(item[3] - item[2] for item in run)
        if len(run) < 2 and widest < rect.width * 1.15:
            return rect.y1  # one narrow overflowing line is not a panel
        # Only a trailing panel is furniture. If the column keeps going below it
        # (a question continues under the band), nothing is trimmed.
        threshold = max(2, int(len(self.doc) * 0.15))
        for text, box, _ in self.lines[page_index]:
            if box.y0 <= bottom + 1 or box.y0 >= rect.y1 - 1:
                continue  # outside this region, below it or above it
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            if box.x0 < rect.x0 - edge or box.x1 > rect.x1 + edge:
                continue
            if self.edge_counts[self._edge_key(page, text, box)] >= threshold:
                continue
            return rect.y1
        for drawing in self._content_drawings(page_index):
            box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
            if box.is_empty or box.y0 <= bottom + 1 or box.y0 >= rect.y1 - 1:
                continue
            if min(box.width, box.height) < 2:
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            if box.x0 < rect.x0 - edge or box.x1 > rect.x1 + edge:
                continue
            return rect.y1
        return max(rect.y0, top - 4)

    def _reading_regions(self, page_index, anchors, *, content_bounds=True):
        """Yield source rectangles in band, then column, reading order."""
        page = self.doc[page_index]
        top, bottom = self._content_bounds(page_index, anchors) if content_bounds else (0.0, page.rect.height)
        bands = self._page_bands(page_index)
        breaks = self.section_breaks.get(page_index, [])
        for band_top, band_bottom, heading in bands:
            # Report the printed section band, not the enumerate position:
            # callers compare it with _anchor_order, which counts headings only,
            # and a full-width line also ends a band.
            band = sum(1 for boundary in breaks if boundary.top <= band_top + .5)
            y0, y1 = max(top, band_top), min(bottom, band_bottom)
            if y1 <= y0:
                continue
            for column in self._reading_columns(page_index):
                x0, x1 = self._column_bounds(page_index, column)
                region = fitz.Rect(x0, y0, x1, y1)
                if content_bounds:
                    region.y1 = self._trim_trailing_furniture(page_index, region)
                    if region.y1 <= region.y0:
                        continue
                yield band, column, region, heading

    @staticmethod
    def _edge_key(page, text, rect):
        value = _compact(text)
        # "[2]", "[3]" … are the same piece of page furniture on every page. A
        # value that could also be an option label ("[2]", "(3)") only counts
        # when it sits in the outermost page margin.
        outer_margin = rect.y0 > page.rect.height * 0.96 or rect.y1 < page.rect.height * 0.04
        if (PAGE_FURNITURE.match(value) and not NUMBERED_QUESTION.match(value)
                and not PREFIXED_QUESTION.match(value)
                and (outer_margin or not OPTION_AT_START.match(value))):
            value = re.sub(r"\d+", "#", value)
        return (value, round(rect.x0 / page.rect.width, 2), round(rect.y0 / page.rect.height, 2))

    def _page_drawings(self, page_index):
        if page_index not in self._drawings_by_page:
            try:
                self._drawings_by_page[page_index] = self.doc[page_index].get_drawings()
            except Exception:
                self._drawings_by_page[page_index] = []
        return self._drawings_by_page[page_index]

    @staticmethod
    def _drawing_signature(drawing):
        box = drawing["rect"]
        return (round(box.x0), round(box.y0), round(box.x1), round(box.y1), len(drawing.get("items", [])))

    def _content_drawings(self, page_index):
        """Vector drawings of a page without its decoration.

        Artwork drawn at the same place on many pages (a watermark, a column
        separator, header/footer rules) is page furniture, not question content.
        Left in, a watermark's outline is mistaken for fraction bars and glues
        every diagram on the page into one useless page-sized cluster.
        """
        if self._decoration_signatures is None:
            counts = Counter()
            for index in range(len(self.doc)):
                if index in self.ocr_pages:
                    continue
                counts.update({self._drawing_signature(d) for d in self._page_drawings(index)})
            threshold = max(3, -(-len(self.doc) * 3 // 10))  # at least 3 pages and 30%
            self._decoration_signatures = {sig for sig, count in counts.items() if count >= threshold}
        return [d for d in self._page_drawings(page_index)
                if self._drawing_signature(d) not in self._decoration_signatures]

    def _ruled_tables(self, page_index):
        """Ruled tables found from the page's own lines, ignoring decoration.

        A watermark's outline otherwise fuses real tables and nearby diagrams
        into one bogus page-wide "table".
        """
        page = self.doc[page_index]
        drawings = self._content_drawings(page_index)
        outlines = [drawing for drawing in drawings if _is_large_thin_outline(drawing, page.rect)]
        paths = [drawing for drawing in drawings if not _is_large_thin_outline(drawing, page.rect)]
        try:
            return _capture_geometric_tables(page, paths=paths)
        except TypeError as exc:
            if not re.search(r"unexpected keyword argument [\"']paths[\"']", str(exc)):
                raise

        # PyMuPDF 1.24 has no ``paths`` parameter. Retain its page-wide
        # candidates, then try bounded clips around clusters of the remaining
        # source drawings inside a removed outline. This can separate a table
        # from its surrounding question box without manufacturing any lines.
        # Candidate tables still pass the usual question/choice-boundary and
        # cell validation below; uncertain material remains in source crops.
        tables = _capture_geometric_tables(page)
        if not outlines:
            return tables
        try:
            clusters = page.cluster_drawings(drawings=paths, x_tolerance=5, y_tolerance=5)
            clips = []
            for cluster in clusters:
                box = fitz.Rect(cluster) & page.rect
                if (box.is_empty or box.width < 25 or box.height < 25
                        or box.get_area() > page.rect.get_area() * .8):
                    continue
                if any((box & fitz.Rect(outline["rect"])).get_area() >= box.get_area() * .8
                       for outline in outlines):
                    clips.append(box)
            # Bound work on extremely complex pages; page-wide detection above
            # is still retained if a later cluster is not inspected.
            for box in sorted(clips, key=lambda item: item.get_area(), reverse=True)[:24]:
                clip = (box + (-1, -1, 1, 1)) & page.rect
                for table in _capture_geometric_tables(page, limit=100 - len(tables), clip=clip):
                    candidate = fitz.Rect(table.bbox)
                    if not any(table.row_count == old.row_count and table.col_count == old.col_count
                               and max(abs(a - b) for a, b in zip(candidate, old.bbox)) <= 1
                               for old in tables):
                        tables.append(table)
                if len(tables) >= 100:
                    break
        except Exception:
            self.log(f"Warning: Page {page_index + 1}: isolated table detection failed; review the original page.")
        return tables

    def _text_unit(self, page_index):
        heights = [rect.height for _, rect, _ in self.lines[page_index] if rect.height > 0]
        return median(heights) if heights else 10.0

    def _has_math_residue(self, question):
        """True when a segment holds 2-D maths/layout plain text cannot capture."""
        for segment in question.segments:
            if segment.page_index in self.ocr_pages:
                continue
            tables = [fitz.Rect(table.bbox)
                      for table in self._tables_by_page.get(segment.page_index, [])]
            try:
                if math_residue(self.doc[segment.page_index], segment.rect,
                                self._content_drawings(segment.page_index), tables):
                    return True
            except Exception:
                continue
        return False

    def _normalize_symbols(self, page_index, text):
        table = self._symbol_tables.get(page_index)
        return text.translate(table) if table else text

    def _numbered_anchors(self):
        """Find plain numeric question labels only when option evidence exists.

        Numbered instructions, decimal fragments and numbered options can look
        like question labels. Use the outer margin and a sequential option run
        to establish anchors rather than accepting every ``1.``/``1)`` line.
        """
        candidates = []
        repeated_threshold = max(2, int(len(self.doc) * 0.15))
        for anchor in self.numbered:
            if not self._is_primary_anchor(anchor):
                continue
            page = self.doc[anchor.page_index]
            source_line = next((text for text, box, _ in self.lines[anchor.page_index]
                                if box == anchor.rect), "")
            if re.match(r"^\d+\.\s+\d+\s*$", source_line):
                continue  # e.g. a split decimal 2. 574, not a question
            if self.edge_counts[self._edge_key(page, source_line, anchor.rect)] >= repeated_threshold:
                continue
            candidates.append(anchor)
        if not candidates:
            return []

        # Establish two columns from increasing question numbers at comparable
        # left margins in the two halves, not from arbitrary right-hand options.
        for page_index in {anchor.page_index for anchor in candidates}:
            page = self.doc[page_index]
            left = [a for a in candidates if a.page_index == page_index and a.rect.x0 / page.rect.width < .30]
            right = [a for a in candidates if a.page_index == page_index and .45 <= a.rect.x0 / page.rect.width < .75]
            if left and right:
                lx = min(a.rect.x0 / page.rect.width for a in left)
                rx = min(a.rect.x0 / page.rect.width for a in right)
                lgroup = [a for a in left if abs(a.rect.x0 / page.rect.width - lx) <= .02]
                rgroup = [a for a in right if abs(a.rect.x0 / page.rect.width - rx) <= .02]
                if (len(lgroup) + len(rgroup) >= 3 and abs((rx - .5) - lx) <= .05
                        and min(a.number for a in rgroup) > max(a.number for a in lgroup)):
                    self.two_columns = True
                    break
        self._refresh_columns()

        def col(anchor):
            return self._column_of(anchor)

        def order(anchor):
            return self._anchor_order(anchor)

        def region_text(anchor, following):
            # A differently indented numbered question can intervene before the
            # next member of this margin group (notably after a cover page).
            # Do not use that other question's choices to confirm the cover.
            for other in sorted(candidates, key=order):
                if order(other) <= order(anchor) or (following and order(other) >= order(following)):
                    continue
                if other.number > anchor.number:
                    continue
                line = next((text for text, box, _ in self.lines[other.page_index] if box == other.rect), "")
                body = line[len(other.label):].strip()
                question_like = ("?" in body or bool(re.match(
                    r"(?i)^(?:which|what|why|how|find|calculate|choose|identify|select)\b|^(?:क्या|कौन|किस)", body)))
                if question_like:
                    following = other
                    break
            # Read through the same band/column sequence used for extraction,
            # including a bounded continuation into the next page. Otherwise a
            # choice from a later section could falsely confirm this anchor.
            start_page = anchor.page_index
            start_region = order(anchor)[:3]
            end_region = order(following)[:3] if following else None
            last_page = min(len(self.doc) - 1, start_page + 1,
                            following.page_index if following else len(self.doc) - 1)
            pieces = []
            for page_index in range(start_page, last_page + 1):
                page_anchors = [a for a in candidates if a.page_index == page_index]
                for band, column, region, _ in self._reading_regions(page_index, page_anchors):
                    key = (page_index, band, column)
                    if key < start_region:
                        continue
                    if end_region and key > end_region:
                        break
                    if key == start_region:
                        region.y0 = max(region.y0, anchor.rect.y0 - 5)
                    if end_region and key == end_region:
                        region.y1 = min(region.y1, following.rect.y0 - 5)
                    if region.y1 > region.y0:
                        pieces.append(self._text_in_rect(page_index, region))
                    if end_region and key == end_region:
                        break
            body = "\n".join(pieces)
            return re.sub(r"(?<!\w)" + re.escape(anchor.label.strip()) + r"(?!\d)", "", body, count=1)

        # Cluster margins instead of assuming the leftmost number in the PDF
        # is a question; a cover can have instructions at a different indent.
        groups = []
        positioned = sorted(((a.rect.x0 / self.doc[a.page_index].rect.width
                              - col(a) / self._columns_on(a.page_index), a)
                             for a in candidates), key=lambda pair: pair[0])
        for position, anchor in positioned:
            if groups and abs(position - median(value for value, _ in groups[-1])) <= .015:
                groups[-1].append((position, anchor))
            else:
                groups.append([(position, anchor)])

        best = []
        alternatives = []
        best_score = (0, 0, 0)
        for group in groups:
            aligned = sorted((anchor for _, anchor in group), key=order)
            # If numeric choices are printed at exactly the question margin,
            # identify an ordered 1,2,... answer run after a question-like line.
            # Reject this interpretation when a candidate itself contains an
            # independent option run (then it may be another question).
            choice_ids = set()
            for index, candidate in enumerate(aligned):
                if candidate.number != 1 or index == 0 or id(candidate) in choice_ids:
                    continue
                previous = aligned[index - 1]
                if (order(previous)[:3] != order(candidate)[:3]
                        or candidate.rect.y0 - previous.rect.y0 > 180):
                    continue
                previous_line = next((text for text, box, _ in self.lines[previous.page_index]
                                      if box == previous.rect), "")
                remainder = previous_line[len(previous.label):].strip()
                if len(remainder) < 12 and "?" not in remainder:
                    continue
                run = [candidate]
                for later in aligned[index + 1:]:
                    if (order(later)[:3] != order(candidate)[:3]
                            or later.number != len(run) + 1 or later.number > 5
                            or later.rect.y0 - run[-1].rect.y0 > 120):
                        break
                    if len(parse_options(region_text(run[-1], later))[1]) >= 2:
                        break
                    run.append(later)
                if len(run) >= 2:
                    choice_ids.update(id(item) for item in run)
            aligned = [a for a in aligned if id(a) not in choice_ids]
            confirmed = []
            for index, anchor in enumerate(aligned):
                following = aligned[index + 1] if index + 1 < len(aligned) else None
                if len(parse_options(region_text(anchor, following))[1]) >= 2:
                    confirmed.append(anchor)
            score = (len(confirmed), len({a.number for a in confirmed}), len(aligned))
            alternatives.extend(confirmed)
            if score > best_score:
                # Preserve otherwise unsupported questions when their number
                # fills an unambiguous gap in a confirmed sequence. Their
                # content/options are explicitly flagged, not invented.
                selected = []
                for index, anchor in enumerate(aligned):
                    if anchor in confirmed:
                        selected.append(anchor)
                        continue
                    previous = selected[-1] if selected else None
                    following = next((a for a in aligned[index + 1:] if a in confirmed), None)
                    between = (previous and following and anchor.number == previous.number + 1
                               and anchor.number < following.number)
                    first = (not previous and following and anchor.number + 1 == following.number
                             and not any(a.number == anchor.number for a in aligned[index + 1:aligned.index(following)]))
                    line = next((text for text, box, _ in self.lines[anchor.page_index] if box == anchor.rect), "")
                    body = line[len(anchor.label):].strip() if line.startswith(anchor.label) else line
                    last = (previous and not following and anchor.number == previous.number + 1
                            and ("?" in line or (len(confirmed) >= 3 and len(body) >= 12)))
                    if between or first or last:
                        anchor.inferred = True
                        selected.append(anchor)
                best, best_score = selected, score
        # A paper can shift its question margin between pages or columns.
        # Extend a confirmed sequence only with separately confirmed anchors in
        # the correct source order. Repeat until stable: if the best group is
        # the right column, Q1 and Q2 cannot be attached until Q3 is attached.
        ordered_alternatives = sorted(alternatives, key=order)
        while True:
            changed = False
            for anchor in ordered_alternatives:
                if anchor in best or any(item.number == anchor.number for item in best):
                    continue
                combined = sorted(best + [anchor], key=order)
                position = combined.index(anchor)
                previous = combined[position - 1] if position else None
                following = combined[position + 1] if position + 1 < len(combined) else None
                fits_before = following and anchor.number + 1 == following.number and (not previous or previous.number < anchor.number)
                fits_after = previous and previous.number + 1 == anchor.number and (not following or anchor.number < following.number)
                if fits_before or fits_after:
                    best, changed = combined, True
            if not changed:
                break
        return best

    def _anchors(self):
        prefixed = [anchor for anchor in self.prefixed if self._is_primary_anchor(anchor)]
        plain = [anchor for anchor in self.numbered if self._is_primary_anchor(anchor)]
        if not prefixed:
            return self._numbered_anchors()
        leaders = {}
        for anchor in prefixed:
            page = self.doc[anchor.page_index]
            column = self._column_of(anchor)
            offset = anchor.rect.x0 / page.rect.width - column / self._columns_on(anchor.page_index)
            leaders.setdefault(column, []).append(offset)
        all_leaders = [value for values in leaders.values() for value in values]
        leaders = {column: median(values) for column, values in leaders.items()}

        def column_of(anchor):
            return self._column_of(anchor)

        def reading_order(anchor):
            return self._anchor_order(anchor)

        if prefixed and len(plain) >= max(6, len(prefixed) * 2):
            # A few Q1/Q2 references, section headings or formula labels must
            # not override a long, coherent plain-numbered paper. Require a
            # strong sequence rather than merely counting all digit labels,
            # since numeric answer choices can also look like question labels.
            numbered = self._numbered_anchors()
            longest = run = 0
            previous_number = None
            for anchor in numbered:
                run = run + 1 if anchor.number == (previous_number or 0) + 1 else 1
                longest = max(longest, run)
                previous_number = anchor.number
            if (len(numbered) >= max(6, len(prefixed) * 2)
                    and longest >= 6):
                numbers = {anchor.number for anchor in numbered}
                combined = list(numbered)
                ignored = 0
                for candidate in sorted(prefixed, key=reading_order):
                    if candidate.number in numbers:
                        ignored += 1
                        continue
                    before = [item for item in combined if reading_order(item) < reading_order(candidate)]
                    after = [item for item in combined if reading_order(item) > reading_order(candidate)]
                    previous = max(before, key=reading_order) if before else None
                    following = min(after, key=reading_order) if after else None
                    sequential = ((previous and candidate.number == previous.number + 1)
                                  or (following and candidate.number + 1 == following.number))
                    neighbour = previous or following
                    margin_ok = False
                    if neighbour:
                        def relative_margin(item):
                            page_width = max(self.doc[item.page_index].rect.width, 1)
                            count = self._columns_on(item.page_index)
                            return item.rect.x0 / page_width - self._column_of(item) / count
                        margin_ok = abs(relative_margin(candidate) - relative_margin(neighbour)) < 0.04
                    if sequential and margin_ok:
                        combined.append(candidate)
                        numbers.add(candidate.number)
                    else:
                        ignored += 1
                if ignored:
                    # Reported after counting: a cover page that repeats
                    # "Q.1 - Q.45" is not a missing-question warning when the
                    # paper's own declared total is met exactly.
                    self.ignored_question_labels = True
                return sorted(combined, key=reading_order)

        aligned = []
        for anchor in plain:
            page = self.doc[anchor.page_index]
            column = column_of(anchor)
            expected = leaders.get(column, median(all_leaders) if all_leaders else None)
            offset = anchor.rect.x0 / page.rect.width - column / self._columns_on(anchor.page_index)
            if expected is not None and abs(offset - expected) <= 0.025:
                aligned.append(anchor)

        # Numeric answer labels may align with an explicit Q label. Treat an
        # adjacent 1,2,... run following a question as choices, not new
        # question anchors. The prefixed anchors also bound the run.
        ordered = sorted(prefixed + aligned, key=reading_order)
        numeric_choices = set()
        for index, candidate in enumerate(ordered):
            if candidate.prefixed or candidate.number != 1 or index == 0:
                continue
            previous = ordered[index - 1]
            if (reading_order(previous)[:3] != reading_order(candidate)[:3]
                    or candidate.rect.y0 - previous.rect.y0 > 180):
                continue
            if not previous.prefixed:
                line = next((text for text, box, _ in self.lines[previous.page_index] if box == previous.rect), "")
                if len(line[len(previous.label):].strip()) < 12 and "?" not in line:
                    continue
            run = [candidate]
            for later in ordered[index + 1:]:
                if (later.prefixed or reading_order(later)[:3] != reading_order(candidate)[:3]
                        or later.number != len(run) + 1 or later.number > 5
                        or later.rect.y0 - run[-1].rect.y0 > 120):
                    break
                page = self.doc[candidate.page_index]
                column = column_of(candidate)
                x0, x1 = self._column_bounds(candidate.page_index, column)
                between = self._text_in_rect(candidate.page_index, fitz.Rect(
                    x0, max(0, run[-1].rect.y0 - 5), x1, later.rect.y0 - 5))
                between = re.sub(r"(?<!\w)" + re.escape(run[-1].label.strip()) + r"(?!\d)", "", between, count=1)
                if len(parse_options(between)[1]) >= 2:
                    break  # a numbered question with its own choices
                run.append(later)
            if len(run) >= 2:
                numeric_choices.update(id(item) for item in run)
        aligned = [anchor for anchor in aligned if id(anchor) not in numeric_choices
                   and not re.match(r"^\d+\.\s+\d+\s*$", next(
                       (text for text, box, _ in self.lines[anchor.page_index] if box == anchor.rect), ""))]

        first_prefixed = min(prefixed, key=reading_order)
        anchors = list(prefixed)
        for anchor in aligned:
            if reading_order(anchor) >= reading_order(first_prefixed):
                anchors.append(anchor)
                continue
            # If the prefixed sequence starts at Q1, earlier numbered lines
            # are front matter, not earlier questions in that sequence.
            if first_prefixed.number == 1:
                continue
            # Numbered questions can precede prefixed ones in a mixed paper.
            # Keep a leading numbered item only when it contains a plausible
            # option list on this page; otherwise it is likely front matter.
            page = self.doc[anchor.page_index]
            column = column_of(anchor)
            x0, x1 = self._column_bounds(anchor.page_index, column)
            following = [
                other.rect.y0 for other in aligned + prefixed
                if other.page_index == anchor.page_index and column_of(other) == column
                and other.rect.y0 > anchor.rect.y0 + 1
            ]
            bottom = min(following) - 5 if following else page.rect.height
            clip = fitz.Rect(x0, max(0, anchor.rect.y0 - 5), x1, bottom)
            text = page.get_text("text", clip=clip, sort=True)
            text = re.sub(r"(?<!\w)" + re.escape(anchor.label.strip()) + r"(?!\d)", "", text, count=1)
            if len(parse_options(text)[1]) >= 2:
                anchors.append(anchor)
        return anchors

    def _content_bounds(self, page_index, anchors):
        page = self.doc[page_index]
        top, bottom = 0.0, page.rect.height
        threshold = max(2, int(len(self.doc) * 0.15))
        sizes = [span["size"] for _, _, spans in self.lines[page_index] for span in spans if span["text"].strip()]
        typical_size = median(sizes) if sizes else 10
        first_y = min((anchor.rect.y0 for anchor in anchors), default=0)
        columns = self._columns_on(page_index)
        if page_index == 0 and columns > 1 and anchors:
            # The first page often has full-width instructions above the first
            # section. They are not a continuation of the last left-column
            # question when the first right-column question starts lower down.
            # Only use an explicit heading before *all selected* anchors, and
            # only on the opening page where no previous question can continue.
            headings = [(text, rect) for text, rect, _ in self.lines[page_index]
                        if rect.y1 < first_y and len(text) <= 160 and "?" not in text
                        and (SECTION_HEADING.match(text) or NUMERICAL_SECTION_TITLE.match(text))]
            if headings:
                _, heading = max(headings, key=lambda item: item[1].y1)
                end = heading.y1
                for drawing in self._page_drawings(page_index):
                    box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
                    if (drawing.get("fill") is not None and box.contains(heading)
                            and box.width >= page.rect.width * .35
                            and box.height <= max(45, heading.height * 4)):
                        end = max(end, box.y1)
                top = max(top, min(first_y, end + 1))
        for text, rect, spans in self.lines[page_index]:
            # Repeated short choice labels at the very top/bottom of many
            # pages are content, not headers or footers. Cropping them can
            # silently remove a question stem or its first/last answer.
            repeated = (self.edge_counts[self._edge_key(page, text, rect)] >= threshold
                        and not OPTION_AT_START.match(text))
            if repeated and rect.y0 < page.rect.height * 0.09:
                top = max(top, rect.y1 + 1)
            elif repeated and rect.y0 > page.rect.height * 0.87:
                bottom = min(bottom, rect.y0 - 1)
            # A large title spanning both columns is not a continuation of
            # the previous question when the right column is read.
            elif (
                columns > 1 and any(rect.x0 < page.rect.width * boundary / columns < rect.x1
                                    for boundary in range(1, columns)) and rect.y1 < first_y
                and rect.y1 < page.rect.height * 0.25
                and max((span["size"] for span in spans), default=0) > typical_size * 1.3
            ):
                top = max(top, rect.y1 + 1)
            # A running head set in a clearly smaller font above every question
            # (a subject/syllabus banner) is not part of any question either.
            elif (
                anchors and rect.y1 < first_y and rect.y1 < page.rect.height * 0.10
                and len(text.strip()) >= 12
                and max((span["size"] for span in spans), default=0) < typical_size * 0.85
            ):
                top = max(top, rect.y1 + 1)
        if anchors:
            # A detected question always wins over furniture detection. Table
            # captions such as "List-I" repeat at the same height on many pages
            # and can sit above the first question of a column; treating that
            # caption as a running header used to crop the region past the
            # question label, silently dropping every question printed at the
            # top of a column. Clamp instead of guessing which line was which.
            top = min(top, min(anchor.rect.y0 for anchor in anchors))
            bottom = max(bottom, max(anchor.rect.y1 for anchor in anchors))
        return top, bottom

    ROUGH_WORK = re.compile(
        r"(?i)\b(?:rough\s+work|space\s+for\s+rough|blank\s+page|"
        r"this\s+page\s+(?:is|left)\s+intentionally)\b")

    def _page_is_noncontent(self, page_index):
        """True for a trailing page that only carries furniture or rough work.

        Such a page has no continuation to attach, so warning about it would
        train reviewers to ignore real misses on other papers. Text, pictures
        and drawn objects are only counted inside the band a question can
        occupy; headers, footers, publisher logos and rough-work pages are not
        content.
        """
        threshold = max(2, int(len(self.doc) * 0.15))
        page = self.doc[page_index]
        top, bottom = page.rect.height * 0.06, page.rect.height * 0.85

        def in_band(box):
            return box.y0 >= top and box.y1 <= bottom

        for text, rect, _ in self.lines[page_index]:
            if not in_band(rect) or self.ROUGH_WORK.search(text):
                continue
            if self.edge_counts[self._edge_key(page, text, rect)] < threshold:
                return False
        for image in self.images[page_index]:
            box = fitz.Rect(image["bbox"]) & page.rect
            if not box.is_empty and in_band(box) and box.get_area() >= page.rect.get_area() * 0.005:
                return False
        for drawing in self._content_drawings(page_index):
            box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0))) & page.rect
            if box.is_empty or not in_band(box):
                continue
            if min(box.width, box.height) < 2:
                continue  # a hairline rule, not a picture
            if _is_long_rule(drawing, page.rect) or _is_large_thin_outline(drawing, page.rect):
                continue
            return False
        return True

    def _decorative_image(self, page_index, image):
        page = self.doc[page_index]
        rect = fitz.Rect(image["bbox"])
        signature = image.get("digest") or image.get("xref")
        repeats = len(self.image_pages.get(signature, ())) >= 2
        near_edge = rect.y0 > page.rect.height * 0.86 or rect.y1 < page.rect.height * 0.10
        spanning_watermark = (
            rect.x0 < page.rect.width / 2 < rect.x1
            and rect.width > page.rect.width * 0.30
            and rect.height > page.rect.height * 0.20
        )
        return repeats and (near_edge or spanning_watermark)

    def _text_rect(self, page_index, rect):
        """Trim a crop edge that only clips the line above.

        Segments are cut a few points above a question label so the printed
        number and any raised superscript are not sliced. Native text clipping
        then also drags in a subscript belonging to the previous line ("Kp",
        "Br3-"), which surfaces as stray letters such as "p" or "y p p" at the
        start of the next question. A line whose centre sits above the crop
        belongs to the earlier question and is dropped from the text.
        """
        rect = fitz.Rect(rect)
        for _, box, _ in self.lines[page_index]:
            if box.y1 <= rect.y0 or box.y0 >= rect.y1:
                continue
            if box.x1 <= rect.x0 or box.x0 >= rect.x1:
                continue
            if (box.y0 + box.y1) / 2 < rect.y0:
                trimmed = max(rect.y0, box.y1)
                if trimmed < rect.y1 - 1:
                    rect.y0 = trimmed
        return rect

    def _text_in_rect(self, page_index, rect):
        page = self.doc[page_index]
        rect = self._text_rect(page_index, rect)
        if page_index not in self.ocr_pages:
            # Inline vertically-stacked fractions (num over den) before reading
            # order can split them across lines and scramble options/statements.
            # Falls back to native text when no reliable fraction rule is found.
            try:
                rebuilt = inline_stacked_fractions(page, rect, self._content_drawings(page_index))
            except Exception:
                rebuilt = None
            text = rebuilt if rebuilt is not None else page.get_text("text", clip=rect, sort=True)
            return self._normalize_symbols(page_index, repair_simple_superscripts(page, rect, text))
        # PyMuPDF ignores clip= when a prebuilt OCR TextPage is passed. Filter
        # OCR spans geometrically instead, so one question/column cannot consume
        # the entire page. OCR spans are usually individual words.
        rows = []
        for text, box, spans in self.lines[page_index]:
            if rect.contains(box):
                value = text
            else:
                selected = [span for span in spans
                            if rect.contains((fitz.Rect(span["bbox"]).tl + fitz.Rect(span["bbox"]).br) / 2)]
                value = _ocr_line_text(selected)
            if value:
                rows.append((box.y0, box.x0, value))
        rows.sort(key=lambda row: (row[0], row[1]))
        return "\n".join(row[2] for row in rows)

    def _segment(self, page_index, rect):
        page = self.doc[page_index]
        images = []
        crossing_image = False
        for image in self.images[page_index]:
            image_rect = fitz.Rect(image["bbox"])
            center = (image_rect.tl + image_rect.br) / 2
            # A scan is ordinarily one full-page raster, not a diagram. Never
            # attach that raster to whichever question happens to contain its
            # centre; source-based figure cropping remains available for review.
            if ((page_index in self.ocr_pages and image_rect.get_area() > page.rect.get_area() * 0.35)
                    or (page_index in self.raster_pages and image_rect.get_area() > page.rect.get_area() * 0.80)):
                continue
            if rect.contains(center) and not self._decorative_image(page_index, image):
                images.append(image_rect)
                crossing_image = crossing_image or not rect.contains(image_rect)

        spans = []
        first_option_y = None
        for text, line_rect, line_spans in self.lines[page_index]:
            center = (line_rect.tl + line_rect.br) / 2
            if rect.contains(center):
                spans.extend(span for span in line_spans if span["text"].strip())
                if OPTION_AT_START.match(text):
                    first_option_y = min(first_option_y, line_rect.y0) if first_option_y is not None else line_rect.y0
        sizes = sorted(span["size"] for span in spans)
        # A run of fractions can contain more small numerator/denominator
        # spans than body spans. A median then mistakes the small glyphs for
        # normal text and silently misses the visual formatting. Use the upper
        # quartile as a conservative body-size reference instead.
        typical_size = sizes[min(len(sizes) - 1, len(sizes) * 3 // 4)] if sizes else 0
        complex_math = any(
            is_type3_font(span["font"])
            or (typical_size and span["size"] < typical_size * 0.80 and re.search(r"\w", span["text"]))
            for span in spans
        )
        return Segment(
            page_index=page_index,
            rect=rect,
            text=self._text_in_rect(page_index, rect),
            images=images,
            has_crossing_image=crossing_image,
            has_complex_math=complex_math,
            has_positioned_scripts=_has_near_size_positioned_scripts(spans),
            first_option_y=first_option_y,
        )

    def _explicit_essay_instructions(self):
        # Only a strong paper-wide instruction is used; a mention of an essay
        # in an ordinary multiple-choice statement is not enough evidence.
        pattern = re.compile(r"\bessay\s+type\s+question\b.{0,100}\bshort\s+note\b.{0,100}\b(?:compulsory|required)\b", re.I)
        for index in range(min(2, len(self.doc))):
            try:
                if index in self.ocr_pages:
                    page, textpage = self.ocr_pages[index]
                    text = page.get_text("text", textpage=textpage)
                else:
                    text = self.doc[index].get_text("text")
                if pattern.search(_compact(text)):
                    return True
            except Exception:
                continue
        return False

    def _declared_question_counts(self):
        """Find explicit paper-wide totals on opening pages, never section totals."""
        patterns = (
            re.compile(r"\btotal\s+(?:number\s+of\s+)?questions?\s*[:=–—-]?\s*(\d{1,4})\b", re.I),
            re.compile(r"\b(?:question\s+paper|test\s+booklet|entire\s+paper|examination)\b"
                       r"[^.]{0,120}?\b(?:contains|has|comprises|consists\s+of)\s+(\d{1,4})\s+"
                       r"(?:multiple[-\s]+choice\s+)?questions?\b", re.I),
        )
        counts = set()
        for index in range(min(2, len(self.doc))):
            try:
                if index in self.ocr_pages:
                    page, textpage = self.ocr_pages[index]
                    text = page.get_text("text", textpage=textpage)
                else:
                    text = self.doc[index].get_text("text")
                text = _compact(text)
                counts.update(int(match.group(1)) for pattern in patterns for match in pattern.finditer(text)
                              if 0 < int(match.group(1)) <= 2000)
            except Exception:
                continue
        return counts

    def _section_types_by_anchor(self, by_page):
        """Find explicit section instructions *before* each question anchor.

        Section headers between questions are often included in the previous
        question's crop. Reading them as part of that earlier question would
        change the wrong type. Track their geometric reading order separately;
        single-question text does not become a paper-wide instruction. This is
        only a heuristic: review remains necessary when headers are absent,
        ambiguous, misordered or OCR has damaged the instructions.
        """
        contexts = {}
        active = None
        heading_text = None
        for page_index in range(len(self.doc)):
            page_anchors = by_page.get(page_index, [])
            for band, column, region, heading in self._reading_regions(page_index, page_anchors, content_bounds=False):
                events = [(anchor.rect.y0, 1, anchor) for anchor in page_anchors
                          if region.x0 <= anchor.rect.x0 < region.x1 and region.y0 <= anchor.rect.y0 < region.y1]
                events.extend((box.y0, 0, text) for text, box, _ in self.lines[page_index]
                              if region.x0 <= box.x0 < region.x1 and region.y0 <= box.y0 < region.y1)
                if heading and column == next(iter(self._reading_columns(page_index))):
                    # The heading bar is excluded from question crops, but its
                    # instructions still apply to the following section.
                    events.append((region.y0 - 1, 0, heading.text))
                events.sort(key=lambda event: (event[0], event[1]))
                for _, kind, item in events:
                    if kind == 1:
                        contexts[id(item)] = active
                        # An instruction after this point belongs to a question
                        # unless it explicitly identifies a section/group.
                        heading_text = None
                        continue
                    text = item.strip()
                    if (not text or PREFIXED_QUESTION.match(text) or NUMBERED_QUESTION.match(text)
                            or OPTION_AT_START.match(text)):
                        continue
                    heading = bool(SECTION_HEADING.match(text) or NUMERICAL_SECTION_TITLE.match(text))
                    if heading:
                        # Even an unknown new section ends a previous cue.
                        active = None
                        heading_text = text
                    elif heading_text is not None:
                        # Some printed instructions wrap across adjacent lines.
                        heading_text = (heading_text + " " + text)[-500:]
                    if not (heading or heading_text is not None or SECTION_SCOPE.search(text)):
                        continue
                    cue = heading_text if heading_text is not None else text
                    matches = set()
                    if MULTIPLE_CORRECT.search(cue):
                        matches.add("multiple")
                    if SINGLE_CORRECT.search(cue) or SINGLE_SECTION_CUE.search(cue):
                        matches.add("single")
                    if (NUMERICAL_SECTION_CUE.search(cue) or NUMERICAL_SECTION_TITLE.match(cue)
                            or heading and re.search(r"\b(?:numerical|numeric|integer)\b", cue, re.I)):
                        matches.add("numerical")
                    # A summary mentioning multiple types is not enough to
                    # assign either type to every question in the section.
                    if len(matches) == 1:
                        active = next(iter(matches))
                    elif len(matches) > 1:
                        active = None
        return contexts

    def _section_lines_before_anchor(self, by_page):
        """Identify certain heading lines only when another question follows.

        The full source segments remain unchanged. An ambiguous heading, an
        unscoped instruction, or a heading without a following anchor is not
        sufficient reason to remove text from the extracted question.
        """
        pending, confirmed = [], []
        for page_index in range(len(self.doc)):
            page_anchors = by_page.get(page_index, [])
            for _, _, region, _ in self._reading_regions(page_index, page_anchors, content_bounds=False):
                events = [(anchor.rect.y0, 1, anchor) for anchor in page_anchors
                          if region.x0 <= anchor.rect.x0 < region.x1 and region.y0 <= anchor.rect.y0 < region.y1]
                events.extend((box.y0, 0, (text, box)) for text, box, _ in self.lines[page_index]
                              if region.x0 <= box.x0 < region.x1 and region.y0 <= box.y0 < region.y1)
                events.sort(key=lambda event: (event[0], event[1]))
                for _, kind, item in events:
                    if kind == 1:
                        # A bare "Part A" or "Section B" can also be part of
                        # a question. Separate it only when a type or group
                        # instruction provides stronger evidence of a boundary.
                        if any(SECTION_SCOPE.search(line) or MULTIPLE_CORRECT.search(line)
                               or SINGLE_CORRECT.search(line) or SINGLE_SECTION_CUE.search(line)
                               or re.search(r"\b(?:numerical|numeric|integer)\b", line, re.I)
                               for _, _, line in pending):
                            confirmed.extend(pending)
                        pending = []
                        continue
                    text, box = item
                    text = text.strip()
                    if (not text or PREFIXED_QUESTION.match(text) or NUMBERED_QUESTION.match(text)
                            or OPTION_AT_START.match(text)):
                        continue
                    if SECTION_BOUNDARY_HEADING.fullmatch(text):
                        pending.append((page_index, fitz.Rect(box), text))
                    elif pending and len(text) <= 240 and SECTION_SCOPE.search(text):
                        pending.append((page_index, fitz.Rect(box), text))
        return confirmed

    def _separate_section_lines(self, question, texts):
        """Remove exact confirmed lines, retaining the full source rectangles."""
        changed = False
        for index, segment in enumerate(question.segments):
            for page_index, box, line in self._section_lines:
                center = (box.tl + box.br) / 2
                if page_index != segment.page_index or not segment.rect.contains(center):
                    continue
                # Match the entire text line, not a substring in a statement or
                # option. If text reconstruction changed it, keep it unchanged.
                line_pattern = r"^[ \t]*" + r"[ \t]+".join(map(re.escape, line.split())) + r"[ \t]*(?:\r?\n|$)"
                texts[index], count = re.subn(line_pattern, "", texts[index], count=1, flags=re.IGNORECASE | re.MULTILINE)
                changed |= bool(count)
        if changed:
            question.issues.append("A following section heading or instruction was separated from this question's text; check the original boundaries.")
        return texts

    def extract(self):
        anchors = self._anchors()
        if not anchors:
            return None
        # A cover page's numbered instructions can win the margin grouping and
        # hide the paper's own first questions; re-check both sides.
        anchors = self._recover_numbered_questions(self._prefer_question_margin(anchors))
        anchors = self._recover_gap_questions(anchors)
        anchors.sort(key=self._anchor_order)
        self._selected_anchors = anchors
        if self.parallel_pages:
            self.log("Parallel numbered columns detected: one text layer was used and the other "
                     "is preserved as source images when boundaries are reliable. Review both languages and the question count.")
        by_page = {}
        for anchor in anchors:
            by_page.setdefault(anchor.page_index, []).append(anchor)
        section_types = self._section_types_by_anchor(by_page)
        self._section_lines = self._section_lines_before_anchor(by_page)
        modes = {self._columns_on(index) for index in range(len(self.doc))}
        description = ({1: "single column", 2: "two columns", 3: "three columns"}.get(next(iter(modes)))
                       if len(modes) == 1 else "mixed page columns")
        self.log(
            f"{'OCR-assisted' if self.ocr_pages else 'Digital'} layout detected: {description}; "
            "matching question labels and figures by their position."
        )
        if self.section_breaks:
            pages = ", ".join(str(index + 1) for index in sorted(self.section_breaks))
            self.log("Section and column reading order was inferred on page(s) " + pages +
                     "; review the original question and choice boundaries.")
            unlabelled = [str(index + 1) for index, breaks in sorted(self.section_breaks.items())
                          if any(item.inferred for item in breaks)]
            if unlabelled:
                self.log("Warning: An unlabelled column break was inferred from a source gap on page(s) " +
                         ", ".join(unlabelled) + "; check for missing continuations or graphics.")
        questions = []
        current = None
        for page_index, page in enumerate(self.doc):
            page_anchors = by_page.get(page_index, [])
            # Ignore back covers after a finished question.  A continuation
            # page without anchors is retained if the preceding item is still
            # incomplete (or has not yet been parsed).
            if not page_anchors and current:
                so_far = "\n".join(seg.text for seg in current.segments)
                if len(parse_options(so_far)[1]) >= 4:
                    # It could be a cover/answer key, or a late illustration
                    # belonging to the previous item. Never attach it by guess,
                    # but do not silently imply that nothing was missed.
                    if ((self.lines[page_index] or self.images[page_index] or self._content_drawings(page_index))
                            and not self._page_is_noncontent(page_index)):
                        message = (f"Unnumbered page {page_index + 1} was not assigned after this apparently complete question; "
                                   "check it for a continuation, figure or separate material.")
                        current.issues.append(message)
                        self.log("Warning: " + message)
                    continue
            previous_band = None
            for band, column, region, heading in self._reading_regions(page_index, page_anchors):
                if previous_band is not None and band != previous_band:
                    # An inferred band is not a continuation of the final
                    # question in the previous band. Do not attach its heading,
                    # introductory whitespace or instructions to that question.
                    if current:
                        current.issues.append("A section boundary was inferred after this question; check that its content is complete.")
                    current = None
                previous_band = band
                column_anchors = sorted(
                    (a for a in page_anchors if region.x0 <= a.rect.x0 < region.x1
                     and region.y0 <= a.rect.y0 < region.y1), key=lambda a: a.rect.y0
                )
                start = region.y0
                for anchor in column_anchors:
                    cut = max(region.y0, min(region.y1, anchor.rect.y0 - 5))
                    if current and cut > start:
                        # A thin band in the page's header/footer zone cannot hold
                        # the rest of the question; it is the running head.
                        piece = fitz.Rect(region.x0, start, region.x1, cut)
                        if not (current.segments and
                                (self._is_header_band(page_index, start, cut)
                                 or not self._continues_question(current, page_index, piece))):
                            current.segments.append(self._segment(page_index, piece))
                    current = LayoutQuestion(anchor.number, page_index + 1, anchor.label)
                    section_type = section_types.get(id(anchor))
                    current.multiple_correct_section = section_type == "multiple"
                    current.numerical_section = section_type == "numerical"
                    current.single_correct_section = section_type == "single"
                    if anchor.inferred:
                        current.issues.append("Question numbering was inferred from nearby labels; verify the source and choices.")
                    if anchor.recovered:
                        current.issues.append(
                            "This printed question number was missed by the first layout pass and recovered; "
                            "check its text, choices and boundaries against the source.")
                    if page_index in self.section_breaks:
                        current.issues.append("Section and column order was inferred from the source; verify this question and its choices.")
                    questions.append(current)
                    start = cut
                if current and region.y1 > start and (page_anchors or current.segments):
                    tail = fitz.Rect(region.x0, start, region.x1, region.y1)
                    tail.y1 = self._content_end_in_region(page_index, tail)
                    # A band thinner than a printed line cannot hold the rest of
                    # the question; it is the next page's header or a rule.
                    if tail.y1 > tail.y0 and not (
                            current.segments and
                            (self._is_header_band(page_index, tail.y0, tail.y1)
                             or not self._continues_question(current, page_index, tail))):
                        current.segments.append(self._segment(page_index, tail))

        possible_multi = False
        essay_instructions = self._explicit_essay_instructions()
        if essay_instructions:
            self.log("Warning: The paper specifies essay and short-note answers. Single-choice CBT grading does not support these questions.")
        for question in questions:
            self._finalize(question)
            source_text = " ".join(segment.text for segment in question.segments)
            essay_parts = (len(question.options) < 3 or
                           (re.search(r"\bmarks\s*[:.]\s*\d+", source_text, re.I) and
                            re.search(r"^\s*OR\s*$", source_text, re.I | re.M)))
            if essay_instructions and essay_parts:
                # Subparts (a)/(b) and OR alternatives are not MCQ answers.
                # Preserve the source text as-is, remove the misleading parsed
                # options, and leave any option-assigned figures unassigned.
                label = re.compile(r"(?<!\w)" + re.escape(question.label.strip()) + r"(?!\d)")
                question.text = _compact(label.sub("", source_text, count=1))
                question.options = []
                question.tables = []
                for figure in question.extra_figures:
                    if figure.get("option_key"):
                        figure["option_key"] = None
                question.issues.insert(0, "Printed essay/short-note questions cannot be graded as single-choice answers; review or exclude this item.")
            # A section instruction found before this anchor is a safety cue,
            # not an answer key. Later/unknown sections end the earlier cue.
            # A phrase in one question can also be a section instruction whose
            # heading was lost. Continue to warn, but don't force later types
            # without explicit evidence that it applies to the whole section.
            if question.single_correct_section or question.numerical_section:
                possible_multi = False
            multi = MULTIPLE_CORRECT.search(question.text)
            single = SINGLE_CORRECT.search(question.text)
            if single and (not multi or single.start() > multi.start()):
                possible_multi = False
            elif multi:
                possible_multi = True
            if question.multiple_correct_section:
                question.issues.append("Printed section instructions may allow multiple correct choices. Confirm the type, key and marking rules against the original.")
            elif question.numerical_section:
                question.issues.append("Printed section instructions indicate numerical answers. Confirm the type, key and marking rules against the original.")
            elif possible_multi:
                question.issues.append("Earlier instructions may allow multiple correct choices. Check whether they apply here and confirm the type and marking rules.")
            if len(question.options) < 2:
                question.issues.append("A complete supported answer-choice list was not found; image-only, numerical or incomplete questions need manual review.")
            elif len(question.options) < 5:
                expected = {option["key"] for option in question.options}
                possible = {_normalize_option(_option_raw(match))
                            for option in question.options for match in OPTION_MARKER.finditer(option.get("text", ""))}
                if any(key not in expected and key > max(expected) for key in possible):
                    question.issues.append("Additional option labels may be embedded in an extracted choice; verify the choice boundaries.")
        declared = self._declared_question_counts()
        if getattr(self, "ignored_question_labels", False) and not (
                len(declared) == 1 and next(iter(declared)) == len(questions)):
            self.log("Warning: Some isolated Q labels were treated as references rather than "
                     "questions; review the question count and the original paper.")
        if len(declared) == 1:
            expected = next(iter(declared))
            if expected != len(questions):
                self.log(f"Warning: The paper states {expected} questions, but {len(questions)} were detected. "
                         "Check for missing or duplicated items; do not assume the printed total is correct.")
        elif len(declared) > 1:
            self.log("Warning: Conflicting paper-wide question totals were found; verify the question count manually.")
        if questions and questions[0].number > 1:
            self.log(f"Warning: The first detected question is {questions[0].number}; "
                     "earlier questions may be missing or intentionally omitted.")
        counts = Counter(question.number for question in questions)
        duplicates = sorted(number for number, count in counts.items() if count > 1)
        if duplicates:
            self.log("Warning: Repeated question numbers detected: " + ", ".join(map(str, duplicates)) + ". Review the numbering.")
            for question in questions:
                if question.number in duplicates:
                    question.issues.append("Duplicate question number; compare with the source.")
        gaps = [
            (previous.number, current.number)
            for previous, current in zip(questions, questions[1:])
            if current.number > previous.number + 1
        ]
        if gaps:
            jumps = ", ".join(f"{start} to {end}" for start, end in gaps[:10])
            self.log(f"Warning: Question numbers jump from {jumps}. Check for missing questions or intentional gaps.")
        backwards = [(previous, current) for previous, current in zip(questions, questions[1:])
                     if current.number < previous.number]
        if backwards:
            jumps = ", ".join(f"{previous.number} to {current.number}" for previous, current in backwards[:10])
            self.log(f"Warning: Question numbers move backwards from {jumps}. This can be a section reset or an uncertain reading order; check the original pages.")
            for previous, current in backwards:
                for question in (previous, current):
                    question.issues.append("Numbering moves backwards here; verify the section and source-crop order.")
        return questions

    def _structured_table_text(self, question, texts):
        """Replace confidently isolated ruled or text-aligned table regions."""
        has_reference = bool(TABLE_REFERENCE.search(" ".join(texts)))
        # Never consume a grid of answer choices as if it were a question
        # table, even when the statement happens to mention a table elsewhere.
        joined = "\n".join(texts)
        _, preliminary, offset, _ = parse_options(joined)
        first_option_segment = None
        if offset is not None:
            cursor = 0
            for segment_index, value in enumerate(texts):
                if offset < cursor + len(value) + 1:
                    first_option_segment = segment_index
                    break
                cursor += len(value) + 1
        previous_options = question.options
        question.options = preliminary
        markers = self._option_label_boxes(question, joined, offset)
        aligned = self._aligned_line_choices(question, joined, offset)
        if aligned and sum(map(len, markers.values())) == len(preliminary):
            markers = aligned[3]
        question.options = previous_options
        output = []
        last_table_segment = None
        last_table_geometry = None
        for index, segment in enumerate(question.segments):
            page = self.doc[segment.page_index]
            if segment.page_index not in self._tables_by_page:
                try:
                    # A raster scan has no usable vector rulings for this
                    # detector; OCR text alone cannot establish a cell grid.
                    self._tables_by_page[segment.page_index] = (
                        [] if segment.page_index in self.ocr_pages else (self._ruled_tables(segment.page_index) if hasattr(self, '_ruled_tables') else _find_geometric_tables(page).tables[:100])
                    )
                except Exception:
                    self._tables_by_page[segment.page_index] = []
                    self.log(f"Warning: Page {segment.page_index + 1}: table detection failed; review the original page.")
            candidates = []
            tables = [(table, False) for table in self._tables_by_page[segment.page_index]]
            # Borderless tables have no vector grid. Run text alignment only
            # for explicitly table/matching questions and clip above the first
            # answer, so ordinary grids of options cannot become table cells.
            # OCR-only pages remain too uncertain for this detector.
            if (has_reference and segment.page_index not in self.ocr_pages
                    and segment.page_index not in self.raster_pages
                    and (first_option_segment is None or index <= first_option_segment)):
                clip = fitz.Rect(segment.rect)
                if first_option_segment == index:
                    option_boxes = [rect for _, rect in markers.get(index, [])]
                    if option_boxes:
                        clip.y1 = min(clip.y1, min(rect.y0 for rect in option_boxes) - 1)
                    else:
                        clip.y1 = clip.y0  # Unknown answer boundary: do not guess.
                if clip.height >= 25 and clip.width >= 35:
                    try:
                        text_tables = _capture_geometric_tables(page, limit=20, clip=clip, strategy="text")
                        tables.extend((table, True) for table in text_tables)
                    except Exception:
                        self.log(f"Warning: Page {segment.page_index + 1}: borderless table detection failed; review the source.")
            for table, borderless in tables:
                box = fitz.Rect(table.bbox)
                # Never silently consume material crossing a question boundary.
                if not (segment.rect + (-1, -1, 1, 1)).contains(box):
                    continue
                # Do not add a text-strategy duplicate of an already accepted
                # ruled grid or replace it with a weaker inferred structure.
                if borderless and any((box & previous[0]).get_area() >= min(box.get_area(), previous[0].get_area()) * .6 for previous in candidates):
                    continue
                cache_key = (segment.page_index, tuple(table.bbox), borderless)
                if cache_key not in self._table_data_cache:
                    try:
                        self._table_data_cache[cache_key] = (borderless_table_from_pdf(page, table)
                                                           if borderless else table_from_pdf(page, table))
                    except Exception:
                        self._table_data_cache[cache_key] = None
                        self.log(f"Warning: Page {segment.page_index + 1}: a table could not be parsed; review the original page.")
                data = deepcopy(self._table_data_cache[cache_key])
                if not data:
                    continue
                if borderless:
                    # Preserve every word in the inferred rectangle. If the
                    # text strategy drops an overflowing/overlapping cell,
                    # retain the original flat text instead of losing it.
                    try:
                        words = page.get_text("words", clip=segment.rect)
                        source_words = [word[4] for word in words if len(word) >= 5
                                        and box.contains((fitz.Rect(word[:4]).tl + fitz.Rect(word[:4]).br) / 2)]
                        tokens = lambda value: Counter(re.findall(r"\w+|[^\w\s]", value, flags=re.UNICODE))
                        if tokens(" ".join(source_words)) != tokens(" ".join(cell["text"] for row in data["rows"] for cell in row)):
                            continue
                    except Exception:
                        continue
                if not has_reference:
                    # A labelled diagram can resemble a grid: for example two
                    # connected bars between end boxes. Require two genuinely
                    # populated rows, not just row-spanning end labels plus one
                    # row of component names, when no table is referenced.
                    dense_rows = sum(sum(bool(cell["text"].strip()) and cell["rowspan"] == 1
                                         for cell in row) >= 2 for row in data["rows"])
                    if table.row_count < 2 or dense_rows < 2:
                        continue
                if first_option_segment is not None:
                    if index > first_option_segment:
                        continue
                    if index == first_option_segment:
                        option_boxes = [rect for _, rect in markers.get(index, [])]
                        # If boundaries cannot be located, do not risk silently
                        # converting answer choices into table cells.
                        if not option_boxes or box.y1 > min(rect.y0 for rect in option_boxes) + 1:
                            continue
                # A horizontal slice must not remove other prose alongside the table.
                outside = False
                for line_text, line_box, _ in self.lines[segment.page_index]:
                    center = (line_box.tl + line_box.br) / 2
                    if segment.rect.contains(center) and box.y0 <= center.y <= box.y1 and not (box + (-2, -2, 2, 2)).contains(center):
                        if line_text.strip():
                            outside = True
                            break
                if not outside and borderless:
                    # A single line box can span both a table cell and prose
                    # beside the table. Check individual words as well, since
                    # replacing a horizontal slice must not remove that prose.
                    for word in words:
                        word_box = fitz.Rect(word[:4])
                        center = (word_box.tl + word_box.br) / 2
                        if (segment.rect.contains(center) and box.y0 <= center.y <= box.y1
                                and not (box + (-2, -2, 2, 2)).contains(center)):
                            outside = True
                            break
                if not outside:
                    # Track the central divider when a header and body are
                    # separated by a page/column break. Only a geometrically
                    # matching two-cell header and four-cell body can merge.
                    row_cells = table.rows[0].cells if table.rows else []
                    boundary = None
                    mid_index = table.col_count // 2 - 1
                    if table.col_count in (2, 4) and len(row_cells) > mid_index and row_cells[mid_index]:
                        boundary = (row_cells[mid_index][2] - box.x0) / box.width
                    for row in data["rows"]:
                        for cell in row:
                            cell["text"] = self._normalize_symbols(segment.page_index, cell["text"])
                    candidates.append((box, data, boundary))
                    if borderless:
                        question.issues.append("Borderless table inferred from source alignment; check all cells against the original.")
            candidates.sort(key=lambda item: item[0].y0)
            if not candidates:
                output.append(texts[index])
                if texts[index].strip():
                    last_table_segment = None
                continue
            fragments = []
            cursor = segment.rect.y0
            for box, data, boundary in candidates:
                if box.y0 < cursor:
                    continue
                before = fitz.Rect(segment.rect.x0, cursor, segment.rect.x1, box.y0)
                if before.height > 0:
                    # The table box can start inside the line above; a raw clip
                    # would carry that line's subscript into this question.
                    before = self._text_rect(segment.page_index, before)
                pre = repair_simple_superscripts(page, before, page.get_text("text", clip=before, sort=True)) if before.height > 0 else ""
                # Label was already removed from texts; remove it again from slices.
                pre = re.sub(r"(?<!\w)" + re.escape(question.label.strip()) + r"(?!\d)", "", pre, count=1)
                fragments.append(pre)
                continuation = (last_table_segment is not None and last_table_segment != index
                                and not pre.strip() and question.tables
                                and question.tables[-1]["columns"] == data["columns"])
                merge_header = False
                if (not continuation and last_table_segment is not None and last_table_segment != index
                        and not pre.strip() and question.tables and last_table_geometry and boundary is not None):
                    previous = question.tables[-1]
                    header = previous["rows"][0] if len(previous["rows"]) == 1 else []
                    prior_width, prior_boundary = last_table_geometry
                    merge_header = (previous["columns"] == 2 and data["columns"] == 4
                        and len(header) == 2 and all(cell["header"] and cell["colspan"] == 1 and cell["rowspan"] == 1 for cell in header)
                        and prior_boundary is not None and abs(prior_boundary - boundary) <= .025
                        and abs(prior_width - box.width) / max(prior_width, box.width) <= .05)
                if merge_header:
                    previous["columns"] = 4
                    for cell in header:
                        cell["colspan"] = 2
                    previous["rows"].extend(data["rows"])
                elif continuation:
                    question.tables[-1]["rows"].extend(data["rows"])
                else:
                    question.tables.append(data)
                    fragments.append(f"\n[[table:{len(question.tables)}]]\n")
                question.table_regions.append((segment.page_index, fitz.Rect(box), fitz.Rect(segment.rect)))
                cursor = box.y1
                last_table_segment = index
                last_table_geometry = (box.width, boundary)
            after = fitz.Rect(segment.rect.x0, cursor, segment.rect.x1, segment.rect.y1)
            if after.height > 0:
                after = self._text_rect(segment.page_index, after)
            post = repair_simple_superscripts(page, after, page.get_text("text", clip=after, sort=True)) if after.height > 0 else ""
            fragments.append(post)
            if post.strip():
                last_table_segment = None
            output.append("\n".join(fragments))
        return output

    def _vector_candidates(self, page_index):
        """Return substantial local line-art clusters as review candidates.

        Table detection can mistake graphs for tables, so accepted table
        regions are excluded later per question rather than discarding every
        candidate that overlaps an unverified page-level table guess.
        """
        if page_index in self._vectors_by_page:
            return self._vectors_by_page[page_index]
        page = self.doc[page_index]
        if page_index in self.ocr_pages:
            self._vectors_by_page[page_index] = []
            return []
        try:
            # Watermarks and page-spanning rules otherwise chain unrelated
            # figures into one page-sized cluster that is then discarded. Short
            # strokes stay: axes, arrows and boxes are what diagrams are made of.
            shaped = [drawing for drawing in self._content_drawings(page_index)
                      if not _is_long_rule(drawing, page.rect)
                      and not _is_large_thin_outline(drawing, page.rect)]
            clusters = page.cluster_drawings(drawings=shaped, x_tolerance=5, y_tolerance=5)
        except Exception:
            self._vectors_by_page[page_index] = []
            self.log(f"Warning: Page {page_index + 1}: vector diagram detection failed; review the original page.")
            return []
        result = []
        for box in clusters:
            box = fitz.Rect(box) & page.rect
            if (box.width < 25 or box.height < 25
                    or box.get_area() > page.rect.get_area() * .30):
                continue
            expanded = box + (-1, -1, 1, 1)
            unit = self._text_unit(page_index)
            if box.height <= 4 * unit and radical_overbars(
                    [d for d in shaped if expanded.contains((d["rect"].tl + d["rect"].br) / 2)], unit, 4.0):
                continue  # a radical sign over an expression, not a figure
            item_count = sum(len(drawing.get("items", [])) for drawing in shaped
                             if expanded.contains((drawing["rect"].tl + drawing["rect"].br) / 2))
            if item_count < 3:
                continue  # a box, underline or a pair of axes is not enough
            result.append(box)
        self._vectors_by_page[page_index] = result
        return result

    def _figure_crop_box(self, page_index, segment, rect):
        """Include nearby short source labels without pulling in prose/options."""
        page = self.doc[page_index]
        box = (rect + (-4, -4, 4, 4)) & segment.rect & page.rect
        vicinity = rect + (-14, -14, 14, 14)
        for text, line, _ in self.lines[page_index]:
            if (len(text.strip()) > 12 or OPTION_AT_START.match(text)
                    or PREFIXED_QUESTION.match(text) or NUMBERED_QUESTION.match(text)):
                continue
            center = (line.tl + line.br) / 2
            if vicinity.contains(center) and segment.rect.contains(line):
                box |= line + (-2, -2, 2, 2)
        return box & segment.rect & page.rect

    def _aligned_line_choices(self, question, text, first_offset):
        """Recover a unique vertical choice run without consuming nested steps.

        The flat parser can mistake numbered steps inside a choice for the next
        option. Only override it when both the original digital page geometry
        and the text have exactly one A-D run at aligned line starts, beginning
        at the same first option. Every other token remains in its original text
        slice. Ambiguous, scanned, multi-segment and multi-column runs keep the
        previous result and require review instead.
        """
        if (len(question.segments) != 1 or first_offset is None
                or [option["key"] for option in question.options] != list("ABCD")):
            return None
        segment = question.segments[0]
        if segment.page_index in self.ocr_pages or segment.page_index in self.raster_pages:
            return None
        initial = OPTION_MARKER.match(text[first_offset:])
        if not initial:
            return None
        signature = (_option_style(_option_raw(initial)),
                     next(name for name, value in initial.groupdict().items() if value))

        def label(match):
            if not match:
                return None
            raw = _option_raw(match)
            kind = next(name for name, value in match.groupdict().items() if value)
            return _normalize_option(raw) if (_option_style(raw), kind) == signature else None

        # Text offsets come from the same processed text that parse_options saw,
        # so even repaired table placeholders and whitespace remain intact.
        text_labels, cursor = [], 0
        for line in text.splitlines(keepends=True):
            start = len(line) - len(line.lstrip(" \t"))
            match = OPTION_MARKER.match(line, start)
            key = label(match)
            if key:
                text_labels.append((key, cursor + match.start(), cursor + match.end()))
            cursor += len(line)
        if ([key for key, _, _ in text_labels] != list("ABCD")
                or text_labels[0][1] != first_offset):
            return None

        # Independently confirm that each line-start label is at the same
        # source margin, not a numbered clause elsewhere on a shared line.
        page = self.doc[segment.page_index]
        source_labels = []
        for block in page.get_text("rawdict", clip=segment.rect).get("blocks", []):
            for line in block.get("lines", []):
                chars = [char for span in line.get("spans", []) for char in span.get("chars", [])]
                value = "".join(char.get("c", "") for char in chars)
                start = len(value) - len(value.lstrip(" \t"))
                match = OPTION_MARKER.match(value, start)
                key = label(match)
                if not key:
                    continue
                line_box = fitz.Rect(line["bbox"])
                if (match.group(0).strip() == question.label.strip()
                        and line_box.y0 <= segment.rect.y0 + 16):
                    continue  # question number, not its first answer
                selected = chars[match.start():match.end()]
                if not selected:
                    continue
                box = fitz.Rect(selected[0]["bbox"])
                for char in selected[1:]:
                    box |= fitz.Rect(char["bbox"])
                if segment.rect.contains((box.tl + box.br) / 2):
                    source_labels.append((key, box))
        source_labels.sort(key=lambda item: (item[1].y0, item[1].x0))
        if ([key for key, _ in source_labels] != list("ABCD")
                or max(box.x0 for _, box in source_labels) - min(box.x0 for _, box in source_labels) > 4
                or any(right.y0 - left.y0 < 4 for (_, left), (_, right) in zip(source_labels, source_labels[1:]))):
            return None

        stem = _compact(text[:text_labels[0][1]])
        options = []
        for index, (key, _, end) in enumerate(text_labels):
            stop = text_labels[index + 1][1] if index + 1 < len(text_labels) else len(text)
            options.append({"key": key, "text": _compact(text[end:stop])})
        return stem, options, text_labels[0][1], {0: source_labels}

    def _option_label_boxes(self, question, text, first_offset):
        """Locate the chosen option run, including several labels on one line.

        Do not use entire line rectangles as markers: two or more image choices
        may share a line, and a numbered question label itself is not option A.
        If an entire matching run cannot be located, leave figures unassigned.
        """
        result = {index: [] for index in range(len(question.segments))}
        if first_offset is None or not question.options:
            return result
        first_match = OPTION_MARKER.match(text[first_offset:])
        if not first_match:
            return result
        chosen_style = _option_style(_option_raw(first_match))
        keys = [option["key"] for option in question.options]
        candidates = []
        skipped_label = False
        for index, segment in enumerate(question.segments):
            if segment.page_index in self.ocr_pages:
                ocr_page, textpage = self.ocr_pages[segment.page_index]
                blocks = ocr_page.get_text("rawdict", textpage=textpage).get("blocks", [])
            else:
                blocks = self.doc[segment.page_index].get_text("rawdict", clip=segment.rect).get("blocks", [])
            page_candidates = []
            for block in blocks:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    chars = [char for span in line.get("spans", []) for char in span.get("chars", [])]
                    line_text = "".join(char.get("c", "") for char in chars)
                    if not chars or not line_text.strip():
                        continue
                    line_box = fitz.Rect(line["bbox"])
                    if not segment.rect.intersects(line_box):
                        continue
                    # A plain numeric question label would otherwise look like
                    # the first answer in a 1)/2) or 1./2. answer list.
                    stripped = line_text.lstrip()
                    label = NUMBERED_QUESTION.match(stripped)
                    if (index == 0 and not skipped_label and label
                            and label.group(0).strip() == question.label.strip()
                            and line_box.y0 <= segment.rect.y0 + 16):
                        skipped_label = True
                        continue
                    accepted = []
                    for match in OPTION_MARKER.finditer(line_text):
                        raw = _option_raw(match)
                        key = _normalize_option(raw)
                        if _option_style(raw) != chosen_style or key not in keys:
                            continue
                        prefix = line_text[:match.start()].strip()
                        if not accepted:
                            if prefix and (len(prefix) > 30 or re.search(r"[A-Za-z]{3,}", prefix)):
                                continue
                        elif key != chr(ord(accepted[-1]) + 1):
                            continue
                        relevant = chars[match.start():match.end()]
                        if not relevant:
                            continue
                        box = fitz.Rect(relevant[0]["bbox"])
                        for char in relevant[1:]:
                            box |= fitz.Rect(char["bbox"])
                        if segment.rect.contains((box.tl + box.br) / 2):
                            page_candidates.append((index, key, box))
                            accepted.append(key)
            # Sort visually across rows, allowing OCR a few points of baseline
            # variation between side-by-side labels.
            rows = []
            for candidate in sorted(page_candidates, key=lambda item: item[2].y0):
                if rows and abs(candidate[2].y0 - rows[-1][0][2].y0) <= 5:
                    rows[-1].append(candidate)
                else:
                    rows.append([candidate])
            for row in rows:
                candidates.extend(sorted(row, key=lambda item: item[2].x0))
        best = []
        for start, candidate in enumerate(candidates):
            if candidate[1] != keys[0]:
                continue
            sequence = [candidate]
            for later in candidates[start + 1:]:
                if len(sequence) == len(keys):
                    break
                if later[1] == keys[len(sequence)]:
                    sequence.append(later)
                elif later[1] == keys[0]:
                    break
            if len(sequence) == len(keys):
                best = sequence  # last complete run, as in parse_options
        for index, key, box in best:
            result[index].append((key, box))
        return result

    def _parallel_source_regions(self, question):
        regions = []
        for segment in question.segments:
            index = segment.page_index
            if index not in self.parallel_pages:
                continue
            primary = sorted((a for a in self._selected_anchors if a.page_index == index),
                             key=lambda a: a.rect.y0)
            alternate = [a for a in self.prefixed + self.numbered
                         if a.page_index == index and not self._is_primary_anchor(a)]
            top, bottom = self._content_bounds(index, primary)
            own = next((a for a in primary if a.number == question.number
                        and segment.rect.y0 <= a.rect.y0 < segment.rect.y1), None)
            following = next((a for a in primary if a.rect.y0 >= segment.rect.y1 - 1), None)
            def counterpart(anchor):
                if not anchor:
                    return None
                options = [a for a in alternate if a.number == anchor.number]
                if not options:
                    return None
                result = min(options, key=lambda a: abs(a.rect.y0 - anchor.rect.y0))
                limit = max(50, self.doc[index].rect.height * .08)
                return result if abs(result.rect.y0 - anchor.rect.y0) <= limit else None
            other = counterpart(own)
            next_other = counterpart(following)
            if (not own and not following) or (own and not other) or (following and not next_other):
                question.issues.append("The parallel-language boundary could not be matched; inspect the original page.")
                continue
            y0 = max(top, other.rect.y0 - 5) if other else top
            y1 = min(bottom, next_other.rect.y0 - 5) if next_other else bottom
            if y1 <= y0 or (not own and segment.rect.y0 > top + 2):
                question.issues.append("The parallel-language boundary could not be matched; inspect the original page.")
                continue
            x0, x1 = self._column_bounds(index, 1 - self.parallel_primary)
            region = fitz.Rect(x0, y0, x1, y1)
            if region.height < 22 and not self._text_in_rect(index, region).strip():
                continue
            regions.append((index, region))
        return regions

    def _save_source_snapshot(self, question, page_index, rect, source):
        """Keep a bounded, original-PDF crop; never draw or infer content."""
        page = self.doc[page_index]
        rect = fitz.Rect(rect) & page.rect
        if rect.is_empty or rect.width < 10 or rect.height < 8:
            return False
        if any(rect.intersects(line) and ANSWER_OR_SOLUTION.search(value)
               for value, line, _ in self.lines[page_index]):
            message = "A source image was omitted because a printed answer or solution may be visible; review the original."
            if message not in question.issues:
                question.issues.append(message)
            return False
        try:
            # The limit applies to the rendered side, including on unusually
            # large physical pages. Original coordinates remain available.
            factor = min(2.0, 2200 / max(rect.width, rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(factor, factor), clip=rect, alpha=False)
            question.extra_figures.append({
                "page": page_index + 1, "box": source_box(page, rect),
                "data": pix.tobytes("png"), "option_key": "", "source": source,
            })
            return True
        except Exception:
            question.issues.append("Could not save an original source image; compare the question with its PDF page.")
            return False

    def _has_positioned_fraction(self, segment, markers):
        """Recognize source geometry of a short bar with glyphs above/below.

        This is only a reason to preserve an image, never a transcription or an
        answer. It also catches fractions whose glyph sizes are identical to
        body text and would therefore evade the font-size heuristic.
        """
        if not markers or segment.page_index in self.ocr_pages:
            return False
        drawings = self._drawings_by_page.get(segment.page_index, [])
        low = min(box.y0 for _, box in markers) - 15
        high = max(box.y1 for _, box in markers) + 35
        spans = [span for _, line, parts in self.lines[segment.page_index]
                 if segment.rect.intersects(line) and low - 15 <= line.y0 <= high + 15
                 for span in parts if span.get("text", "").strip()]
        for drawing in drawings:
            bar = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
            if not (4 <= bar.width <= 80 and bar.height <= 1.5 and low <= bar.y0 <= high
                    and segment.rect.x0 <= bar.x0 < bar.x1 <= segment.rect.x1):
                continue
            above, below = False, False
            for span in spans:
                text = span.get("text", "").strip()
                if len(text) > 8 or not re.search(r"\w", text):
                    continue
                box = fitz.Rect(span["bbox"])
                center = (box.tl + box.br) / 2
                if not bar.x0 - 3 <= center.x <= bar.x1 + 3:
                    continue
                above = above or -16 <= center.y - bar.y0 < -0.5
                below = below or 0.5 < center.y - bar.y0 <= 16
            if above and below:
                return True
        return False

    def _bounded_incomplete_regions(self, question):
        """Yield conservative source regions when no choice list was recovered.

        A next question in the same column provides an end boundary. At a
        page break, require a nearby sequential anchor at the start of the next
        page and a short final region. Never infer options from these images.
        """
        for segment in question.segments:
            index, box = segment.page_index, segment.rect
            page = self.doc[index]
            same_column = [a for a in self._selected_anchors if a.page_index == index
                           and box.x0 <= a.rect.x0 < box.x1]
            starts_here = any(a.number == question.number and abs(a.rect.y0 - box.y0 - 5) <= 1.5
                              for a in same_column)
            if not starts_here:
                continue  # Do not save an unbounded continuation or a cover.
            if any(abs(a.rect.y0 - box.y1 - 5) <= 1.5 for a in same_column):
                yield index, box
                continue
            if index + 1 >= len(self.doc) or box.height > page.rect.height * .65:
                continue
            _, bottom = self._content_bounds(index, [a for a in self._selected_anchors if a.page_index == index])
            if abs(box.y1 - bottom) > 1.5:
                continue
            next_page = [a for a in self._selected_anchors if a.page_index == index + 1]
            if not next_page:
                continue
            next_width = self.doc[index + 1].rect.width
            first = min(next_page, key=lambda a: (int(a.rect.x0 / next_width * self._columns_on(index + 1)), a.rect.y0))
            if first.number == question.number + 1 and first.rect.y0 <= self.doc[index + 1].rect.height * .25:
                yield index, box

    def _preserve_source_snapshots(self, question, markers, first_option_segment):
        """Supplement uncertain maths/scans and tables with source pixels.

        These group images are not assigned to individual choices and do not
        replace any parsed text. The display explains that source labels are in
        their original order; users must review both crop and transcription.
        """
        all_markers = [(key, box) for index in range(len(question.segments))
                       for key, box in markers.get(index, [])]
        complete = (len(question.options) >= 2 and len(all_markers) == len(question.options)
                    and [key for key, _ in all_markers] == [o["key"] for o in question.options])
        fraction_segments = {index for index, segment in enumerate(question.segments)
                             if self._has_positioned_fraction(segment, markers.get(index, []))}
        if fraction_segments and not any("Mathematical formatting" in issue for issue in question.issues):
            question.issues.append("Positioned fraction-like content may be inaccurate; compare with the source.")
        saved_options = False
        if complete and first_option_segment is not None:
            for index in range(first_option_segment, len(question.segments)):
                segment = question.segments[index]
                choice_markers = markers.get(index, [])
                # OCR and scan text can be wrong even when font metrics look
                # ordinary; digital pages need a clear complex-math signal.
                if not choice_markers or not (segment.has_complex_math or segment.has_positioned_scripts
                                              or index in fraction_segments or segment.page_index in self.ocr_pages
                                              or segment.page_index in self.raster_pages):
                    continue
                box = fitz.Rect(segment.rect)
                box.y0 = max(box.y0, min(marker.y0 for _, marker in choice_markers) - 12)
                # Do not capture the rest of a page: it may contain unseen
                # questions or an answer key if segmentation failed. This is a
                # supplemental view, not a promise to include a tall diagram.
                box.y1 = min(box.y1, max(marker.y1 for _, marker in choice_markers) + 35)
                if self._save_source_snapshot(question, segment.page_index, box, "option-source"):
                    saved_options = True
        if saved_options:
            question.issues.append("Original answer choices saved as a source image; check its boundaries, order and extracted text.")

        saved_stem = False
        # A referenced but unstructured table is already preserved as a
        # statement-region table snapshot below; avoid saving identical crops.
        needs_table_fallback = not question.table_regions and TABLE_REFERENCE.search(question.text)
        if complete and first_option_segment is not None and not needs_table_fallback:
            for index, segment in enumerate(question.segments):
                if index > first_option_segment:
                    break
                if not (segment.has_complex_math or segment.has_positioned_scripts or index in fraction_segments
                        or segment.page_index in self.ocr_pages or segment.page_index in self.raster_pages):
                    continue
                box = fitz.Rect(segment.rect)
                if index == first_option_segment:
                    option_boxes = [marker for _, marker in markers.get(index, [])]
                    if not option_boxes:
                        continue
                    box.y1 = min(box.y1, min(marker.y0 for marker in option_boxes) - 3)
                if box.height >= 20 and self._save_source_snapshot(question, segment.page_index, box, "stem-source"):
                    saved_stem = True
        if saved_stem:
            question.issues.append("Original question region saved as a source image; check formulas and extracted text.")

        if len(question.options) < 2:
            # A diagram-only or otherwise incomplete choice list cannot be
            # made gradable safely. Preserve the bounded original pixels to
            # help the reviewer reconstruct it, without inventing any labels.
            saved_incomplete = False
            for page_index, box in self._bounded_incomplete_regions(question):
                saved_incomplete |= self._save_source_snapshot(question, page_index, box, "stem-source")
            if saved_incomplete:
                question.issues.append("Original question and possible choices saved as a source image; manually repair and verify this incomplete item.")

        saved_table = False
        for page_index, box, segment_box in question.table_regions:
            crop = (box + (-3, -3, 3, 3)) & segment_box
            if self._save_source_snapshot(question, page_index, crop, "table-source"):
                saved_table = True
        if needs_table_fallback and complete and first_option_segment is not None:
            # For OCR, a damaged grid, or a rejected table structure, preserve
            # the statement region above the confirmed first option. No cells
            # or table semantics are invented from this screenshot.
            for index, segment in enumerate(question.segments):
                if first_option_segment is not None and index > first_option_segment:
                    break
                crop = fitz.Rect(segment.rect)
                if index == first_option_segment:
                    option_boxes = [box for _, box in markers.get(index, [])]
                    if not option_boxes:
                        continue
                    crop.y1 = min(crop.y1, min(box.y0 for box in option_boxes) - 3)
                if crop.height >= 30 and self._save_source_snapshot(question, segment.page_index, crop, "table-source"):
                    saved_table = True
        if saved_table:
            question.issues.append("Original table or statement region saved as a source image; verify it and all extracted cells.")
        parallel_regions = self._parallel_source_regions(question)
        if parallel_regions:
            question.issues.append("Parallel-language columns were separated; check the other original region and choice order before use.")
            for page_index, box in parallel_regions:
                question.source_regions.append({"page": page_index + 1, "box": source_box(self.doc[page_index], box)})
                self._save_source_snapshot(question, page_index, box, "parallel-source")
        ranks = {"stem-source": 0, "table-source": 1, "parallel-source": 2, "option-source": 3}
        regular = [figure for figure in question.extra_figures if figure["source"] not in ranks]
        snapshots = [figure for figure in question.extra_figures if figure["source"] in ranks]
        snapshots.sort(key=lambda figure: (ranks[figure["source"]], figure["page"]))
        question.extra_figures = regular + snapshots

    def _printed_labels(self):
        """Printed question labels, indexed by page and line position.

        Built from the same candidates the anchors come from, so a wrapped
        value, an inset instruction number or a swallowed option label is not
        mistaken for a question here either.
        """
        cached = getattr(self, "_printed_labels_cache", None)
        if cached is not None:
            return cached
        labels = {}
        for anchor in list(self.numbered) + list(self.prefixed):
            # Two columns print two different questions at exactly the same
            # height, so the position of the label, not just its line, is the key.
            labels.setdefault((anchor.page_index, round(anchor.rect.x0, 1),
                               round(anchor.rect.y0, 1)), set()).add(anchor.number)
        self._printed_labels_cache = labels
        return labels

    def _numbering_ceiling(self):
        """The highest question number this paper can actually print.

        A test paper's solution block or an answer key repeats numbers far past
        the paper's own range; those lines are not a missing question, so the
        crop is not cut on them.
        """
        cached = getattr(self, "_numbering_ceiling_cache", None)
        if cached is not None:
            return cached or None
        declared = self._declared_question_counts()
        ceiling = 0
        if len(declared) == 1:
            ceiling = next(iter(declared))
        else:
            anchors = getattr(self, "_selected_anchors", None) or []
            ceiling = max((anchor.number for anchor in anchors), default=0)
        self._numbering_ceiling_cache = ceiling
        return ceiling or None

    def _trim_following_questions(self, question):
        """Never let one question keep another printed question's text or crop.

        Anchor selection is what splits questions, but when it misses a label
        the previous question's segment runs to the bottom of the band: its crop
        then shows several questions at once and its text mixes them, so the
        reviewer cannot tell which item they are approving. A printed number is
        stronger evidence than a segment edge, so the segment is cut there and
        the reviewer is told what was cut and which number to look for.
        """
        labels = self._printed_labels()
        cut_numbers = []
        kept = []
        for segment in question.segments:
            limit = segment.rect.y1
            for text, box, _ in self.lines[segment.page_index]:
                if box.y1 <= segment.rect.y0 + 1 or box.y0 >= limit - 1:
                    continue
                # Only a label printed in this same column belongs to this
                # segment; the other column prints unrelated numbers at the
                # same height.
                if not segment.rect.x0 - 1 <= box.x0 < segment.rect.x1:
                    continue
                numbers = labels.get((segment.page_index, round(box.x0, 1), round(box.y0, 1)))
                if not numbers:
                    continue
                later = sorted(number for number in numbers if number > question.number)
                if not later:
                    continue
                ceiling = self._numbering_ceiling()
                if ceiling and later[0] > ceiling:
                    continue
                # Some papers print choices as "2) ..." at the question margin.
                # Those are labels to the option parser, never a new question.
                if OPTION_AT_START.match(text.strip()) and later[0] <= 5:
                    continue
                limit = min(limit, box.y0 - 2)
                cut_numbers.append(later[0])
            if limit < segment.rect.y1 - 1:
                segment.rect = fitz.Rect(segment.rect.x0, segment.rect.y0,
                                         segment.rect.x1, max(segment.rect.y0, limit))
                segment.text = self._text_in_rect(segment.page_index, segment.rect)
            # A cut can leave a sliver of a column rule or a page-edge gap; an
            # empty crop shows the reviewer nothing and only adds noise.
            if segment.rect.y1 - segment.rect.y0 >= 2:
                kept.append(segment)
        if len(kept) != len(question.segments):
            question.segments = kept
        if cut_numbers:
            first = min(cut_numbers)
            question.issues.append(
                f"The printed crop and text were stopped at question {first}: the layout pass did not "
                "start a new item there. Check that the following question exists and is numbered.")
            self.log(f"Warning: Q{question.number}: crop stopped at Q{first}, which was not separated "
                     "into its own question; check the paper's numbering.")

    def _finalize(self, question):
        self._trim_following_questions(question)
        texts = [segment.text for segment in question.segments]
        # The source can place a mathematical accent before Q9 on the same
        # visual line. Remove the label within its segment so offsets still
        # identify the right segment for cross-page figures and options.
        label_pattern = re.compile(r"(?<!\w)" + re.escape(question.label.strip()) + r"(?!\d)")
        for index, segment_text in enumerate(texts):
            updated, count = label_pattern.subn("", segment_text, count=1)
            if count:
                # OCR sometimes splits an adjacent question prefix (for
                # example प्रश्न) and its number into separate text lines.
                # Remove only an isolated, geometrically adjacent prefix.
                segment = question.segments[index]
                if segment.page_index in self.ocr_pages and NUMBERED_QUESTION.match(question.label.strip()):
                    lines = self.lines[segment.page_index]
                    number_line = next((box for value, box, _ in lines
                                        if value.lstrip().startswith(question.label.strip())
                                        and box.y0 <= segment.rect.y0 + 16), None)
                    if number_line:
                        for value, box, _ in lines:
                            prefix = value.strip()
                            if (prefix.lower() in {"q", "q.", "question", "प्रश्न", "प्र."}
                                    and abs(box.y0 - number_line.y0) <= 6
                                    and -2 <= number_line.x0 - box.x1 <= 30):
                                updated = re.sub(r"^\s*" + re.escape(prefix) + r"\s*\n", "", updated, count=1, flags=re.I)
                                break
                texts[index] = updated
                break
        texts = self._structured_table_text(question, texts)
        texts = self._separate_section_lines(question, texts)
        text = "\n".join(texts)
        text = re.sub(r"\n{3,}", "\n\n", PRINTED_ANSWER_PROMPT.sub("", text))
        question.text, question.options, first_option_offset, ambiguous = parse_options(text)
        aligned_markers = None
        aligned = self._aligned_line_choices(question, text, first_option_offset)
        if aligned:
            stem, options, first_option_offset, aligned_markers = aligned
            if stem != question.text or options != question.options:
                question.text, question.options = stem, options
                question.issues.append("Option boundaries were recovered from aligned source labels; verify every choice.")
        grid_markers = None
        if first_option_offset is not None and [o["key"] for o in question.options] == ["A", "B"]:
            offset = 0
            first_index = None
            for index, segment_text in enumerate(texts):
                if first_option_offset < offset + len(segment_text) + 1:
                    first_index = index
                    break
                offset += len(segment_text) + 1
            if first_index is not None:
                segment = question.segments[first_index]
                initial = self._option_label_boxes(question, text, first_option_offset)
                ocr = self.ocr_pages.get(segment.page_index)
                page, textpage = ocr if ocr else (self.doc[segment.page_index], None)
                recovered = recover_column_major_grid(page, segment, initial[first_index], question.options,
                                                       OPTION_MARKER, _normalize_option, _option_style, textpage)
                if recovered:
                    question.options, grid = recovered
                    grid_markers = {index: [] for index in range(len(question.segments))}
                    grid_markers[first_index] = grid
                    question.issues.append("Column-major option layout was reordered from source geometry; verify every choice.")
        # Only geometrically unambiguous ruled fractions are converted to
        # LaTeX. A human still needs to verify every complex-math question.
        reconstructed_by_segment = {}
        for segment_index, segment in enumerate(question.segments):
            if grid_markers or segment.page_index in self.ocr_pages or not segment.has_complex_math or not question.options:
                continue
            try:
                reconstructed = reconstruct_option_fractions(
                    self.doc[segment.page_index], segment, question.options, OPTION_MARKER,
                    _normalize_option, self._content_drawings(segment.page_index))
            except Exception:
                self.log(f"Warning: Page {segment.page_index + 1}: math reconstruction failed; review the original page.")
                continue
            reconstructed_by_segment[segment_index] = set(reconstructed)
            for option in question.options:
                if option["key"] in reconstructed:
                    option["text"] = reconstructed[option["key"]]
        # Glyphs with no usable Unicode mapping (unassigned or private-use code
        # points, replacement characters) render as empty boxes. Omit them and
        # say so, rather than showing boxes or pretending the text is complete.
        def readable(value):
            return "".join(char for char in value
                           if char != "�" and unicodedata.category(char) not in ("Cn", "Co"))
        cleaned = [readable(question.text)] + [readable(option["text"]) for option in question.options]
        if cleaned != [question.text] + [option["text"] for option in question.options]:
            question.text = _compact(cleaned[0])
            for option, value in zip(question.options, cleaned[1:]):
                option["text"] = _compact(value)
            question.issues.append("Some symbols have no text mapping in this PDF and were omitted; compare with the source.")
        if any(segment.page_index in self.ocr_pages for segment in question.segments):
            question.issues.append("Local OCR may misread text, formulas, options or diagrams; check the original page.")
        elif any(segment.page_index in self.raster_pages for segment in question.segments):
            question.issues.append("Full-page raster with text layer detected; verify its text, formulas and diagrams against the original.")
        if any(segment.page_index in self.unreadable_pages for segment in question.segments):
            question.issues.append("A scanned page could not be read; the question may be incomplete.")
        if any(ANSWER_OR_SOLUTION.search(segment.text) for segment in question.segments):
            question.issues.append("A printed answer or solution may be included in this question; review before using it in a test.")
        if any(segment.page_index in self.mixed_column_pages for segment in question.segments):
            question.issues.append("Text spans a detected column boundary; this page may contain a mixed layout and needs source review.")
        if ambiguous:
            question.issues.append("Option boundaries may be ambiguous; compare with the source.")
        if any(segment.has_complex_math or segment.has_positioned_scripts for segment in question.segments):
            question.issues.append("Mathematical formatting may be inaccurate; compare with the source.")
        # Two-dimensional maths (nested fractions, limits, multi-row brackets) or a
        # table the text could not linearise mean the written question cannot be
        # trusted on its own; mark it so the review UI shows the source crop.
        if not question.tables and self._has_math_residue(question):
            question.needs_source = True
            question.issues.append("This question has stacked maths or a layout that plain text cannot capture; use the original source excerpt.")
        if question.tables:
            question.issues.append("Extracted table structure needs checking against the source, including merged cells and formulas.")
        elif TABLE_REFERENCE.search(question.text):
            question.issues.append("Table or matching layout may be inaccurate; compare with the source.")
        if any(segment.has_crossing_image for segment in question.segments):
            question.issues.append("A diagram crosses a question or column boundary; check the source.")

        # Keep all original embedded image crops.  Question images before the
        # answer list are attached; option images are assigned only when their
        # geometry is unambiguous. Other candidates remain in a review pool.
        first_option_segment = None
        if first_option_offset is not None:
            offset = 0
            for index, seg_text in enumerate(texts):
                if first_option_offset < offset + len(seg_text) + 1:
                    first_option_segment = index
                    break
                offset += len(seg_text) + 1
        markers = grid_markers or self._option_label_boxes(question, text, first_option_offset)
        if (not grid_markers and aligned_markers
                and sum(map(len, markers.values())) == len(question.options)):
            markers = aligned_markers
        # Flat reading order can interleave wrapped answers printed side by
        # side. Even a simple subscript in the stem marks the whole segment as
        # complex maths. Permit source-token-conserving spatial repair in that
        # case, but never overwrite reconstructed or positioned fractions.
        if first_option_segment is not None and question.options and not grid_markers:
            segment = question.segments[first_option_segment]
            option_markers = markers[first_option_segment]
            safe_math = (not reconstructed_by_segment.get(first_option_segment)
                         and not self._has_positioned_fraction(segment, option_markers))
            if safe_math and len(option_markers) == len(question.options):
                ocr = self.ocr_pages.get(segment.page_index)
                page, textpage = ocr if ocr else (self.doc[segment.page_index], None)
                repaired = reorder_wrapped_options(
                    page, segment, option_markers, question.options, textpage,
                    normalize=lambda value: self._normalize_symbols(segment.page_index, value))
                if repaired and any(option["text"] != repaired[option["key"]] for option in question.options):
                    for option in question.options:
                        option["text"] = repaired[option["key"]]
                    question.issues.append("Wrapped answer text was reordered using source layout; check every option.")
        # Raised numerator/overbar glyphs can sort before the first option
        # label, contaminating the end of the question statement. Remove that
        # short prefix only when source glyphs at the answer row match exactly
        # and every answer on the row was successfully reconstructed.
        if first_option_segment is not None and first_option_offset is not None:
            row_markers = markers[first_option_segment]
            if row_markers:
                first_y = min(box.y0 for _, box in row_markers)
                first_row = [(key, box) for key, box in row_markers if abs(box.y0 - first_y) <= 5]
                prefix = text[:first_option_offset].splitlines()[-1].strip() if text[:first_option_offset].splitlines() else ""
                normalized_prefix = "".join(prefix.split())
                if (normalized_prefix and len(normalized_prefix) <= 30
                        and not re.search(r"[A-Za-z]{2,}", normalized_prefix)
                        and {key for key, _ in first_row} <= reconstructed_by_segment.get(first_option_segment, set())):
                    segment = question.segments[first_option_segment]
                    page = self.doc[segment.page_index]
                    source_chars = []
                    min_x = min(box.x0 for _, box in first_row) - 3
                    for block in page.get_text("rawdict", clip=segment.rect).get("blocks", []):
                        if block.get("type") != 0:
                            continue
                        for line in block.get("lines", []):
                            for span in line.get("spans", []):
                                for char in span.get("chars", []):
                                    box = fitz.Rect(char["bbox"])
                                    if (char.get("c", "").strip() and box.x0 >= min_x
                                            and first_y - 12 <= box.y0 < first_y - .5):
                                        source_chars.append(char["c"])
                    compact_prefix = _compact(prefix)
                    if (Counter(normalized_prefix) == Counter(source_chars)
                            and question.text.endswith(compact_prefix)
                            and len(question.text) > len(compact_prefix)):
                        question.text = question.text[:-len(compact_prefix)].rstrip()

        def label_beside(rect, candidates):
            """The one option label printed beside this figure, if unambiguous.

            Image choices are commonly laid out as ``(1) [graph]`` with the label
            vertically centred on a taller figure. A figure spanning several
            labels of one column (a floated statement figure) matches none.
            """
            hits = sorted((rect.x0 - marker.x1, key) for key, marker in candidates
                          if rect.y0 - 2 <= (marker.y0 + marker.y1) / 2 <= rect.y1 + 2
                          and rect.x0 >= marker.x1 - 3)
            if not hits or (len(hits) > 1 and hits[1][0] - hits[0][0] < 15):
                return None
            return hits[0][1]

        def option_for(rect, candidates):
            beside = label_beside(rect, candidates)
            if beside is not None:
                return beside
            # Require a clear left-to-right column and vertical interval.
            possible = []
            for key, marker in candidates:
                if (rect.x0 < marker.x0 - 3 or rect.y0 < marker.y0 - 3
                        or rect.y0 - marker.y0 > 120):
                    continue
                right = min((other.x0 for _, other in candidates
                             if other.x0 > marker.x0 + 20 and abs(other.y0 - marker.y0) < 12), default=float("inf"))
                if rect.x1 > right + 2:
                    continue
                following = [other.y0 for _, other in candidates
                             if abs(other.x0 - marker.x0) < 20 and other.y0 > marker.y0 + 5]
                if following and rect.y1 > min(following) + 2:
                    continue
                possible.append((rect.y0 - marker.y0, abs(rect.x0 - marker.x0), key))
            possible.sort()
            if not possible or (len(possible) > 1 and possible[0][:2] == possible[1][:2]):
                return None
            return possible[0][2]

        vector_by_segment = {}
        scan_by_segment = {}
        for index, segment in enumerate(question.segments):
            vectors = []
            for rect in self._vector_candidates(segment.page_index):
                if not segment.rect.contains(rect):
                    continue
                if any(page_index == segment.page_index and
                       (rect & box).get_area() >= rect.get_area() * .60
                       for page_index, box, _ in question.table_regions):
                    continue  # a table actually accepted for this question
                # Do not duplicate a vector overlay already inside an embedded
                # raster illustration.
                if any((rect & image).get_area() >= rect.get_area() * .5 for image in segment.images):
                    continue
                vectors.append(rect)
            vector_by_segment[index] = vectors
            scan_by_segment[index] = []
            if segment.page_index in self.ocr_pages or segment.page_index in self.raster_pages:
                try:
                    scanned = scanned_graphic_candidates(
                        self.doc[segment.page_index], segment.rect, self.lines[segment.page_index])
                    # A vector overlay on a scanned page is also visible to the
                    # pixel detector; do not duplicate the same source figure.
                    scan_by_segment[index] = [rect for rect in scanned if not any(
                        (rect & vector).get_area() >= min(rect.get_area(), vector.get_area()) * .60
                        for vector in vectors)]
                except Exception:
                    self.log(f"Warning: Page {segment.page_index + 1}: scanned diagram detection failed; review the original page.")

        # An intervening continuation can contain only a diagram, with no PDF
        # text or embedded image object at all. Preserve its original pixels
        # when visible graphics are detected instead of silently omitting that
        # page from an image-first question. Ownership is still uncertain.
        graphic_only = set()
        for index, segment in enumerate(question.segments):
            if segment.text.strip() or segment.images:
                continue
            visible = bool(vector_by_segment[index] or scan_by_segment[index])
            if not visible and segment.page_index not in self.ocr_pages:
                page = self.doc[segment.page_index]
                for drawing in self._content_drawings(segment.page_index):
                    box = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
                    if (box.width >= 3 and box.height >= 3 and not _is_long_rule(drawing, page.rect)
                            and not _is_large_thin_outline(drawing, page.rect)
                            and segment.rect.contains((box.tl + box.br) / 2)):
                        visible = True
                        break
            if not visible and (segment.page_index in self.ocr_pages or segment.page_index in self.raster_pages):
                visible = bool(bounded_ink_candidate(self.doc[segment.page_index], segment.rect,
                                                     self.lines[segment.page_index]))
            if visible:
                graphic_only.add(index)
        if graphic_only:
            question.issues.append("A graphics-only continuation was retained as a source crop; verify its ownership and completeness.")
        question.source_regions = [
            {"page": segment.page_index + 1, "box": source_box(self.doc[segment.page_index], segment.rect)}
            for index, segment in enumerate(question.segments)
            if segment.text.strip() or segment.images or index in graphic_only
        ]
        graphic_stems = []
        for index, vectors in vector_by_segment.items():
            first_y = min((rect.y0 for _, rect in markers[index]), default=None)
            for rect in vectors + scan_by_segment[index]:
                if first_option_segment is None or index < first_option_segment or (
                    index == first_option_segment and first_y is not None and rect.y1 < first_y
                ):
                    graphic_stems.append((index, rect))

        main_figures = []
        for index, segment in enumerate(question.segments):
            page = self.doc[segment.page_index]
            page_markers = markers[index]
            first_y = min((rect.y0 for _, rect in page_markers), default=None)
            sources = [(rect, "embedded") for rect in segment.images] + [
                (rect, "vector") for rect in vector_by_segment[index]
            ] + [(rect, "scan") for rect in scan_by_segment[index]]
            for rect, source in sources:
                if rect.get_area() > page.rect.get_area() * 0.55:
                    question.issues.append("Full-page image cannot be assigned as a diagram; compare with the source.")
                    continue
                overhang = False
                unknown_position = first_option_segment is not None and index == first_option_segment and first_y is None
                in_options = first_option_segment is not None and (
                    index > first_option_segment
                    or (index == first_option_segment and first_y is not None
                        and (rect.y0 >= first_y - 3 or label_beside(rect, page_markers) is not None))
                )
                if source in ("vector", "scan"):
                    rect = self._figure_crop_box(segment.page_index, segment, rect)
                elif not segment.rect.contains(rect):
                    inside = rect & segment.rect
                    if inside.get_area() >= rect.get_area() * 0.70:
                        rect = inside
                    elif (index == 0 and rect.x0 >= segment.rect.x0 - 1 and rect.x1 <= segment.rect.x1 + 1
                          and rect.y1 <= segment.rect.y1 and 0 < segment.rect.y0 - rect.y0 <= 12):
                        # An inline image on the question's first line may stand
                        # a little taller than that line; it still belongs here.
                        overhang = True
                target = None if unknown_position else option_for(rect, page_markers) if in_options else ""
                if source in ("vector", "scan"):
                    description = "vector" if source == "vector" else "scanned-page"
                    question.issues.append(f"Possible {description} diagram detected; check its crop and assignment against the source.")
                    if (target == "" and (not FIGURE_REFERENCE.search(question.text)
                                          or len(graphic_stems) != 1 or main_figures)):
                        target = None
                if in_options or unknown_position:
                    question.issues.append("Possible option image detected; check its assignment against the source.")
                if not segment.rect.contains(rect) and not overhang:
                    target = None
                try:
                    # Bound memory on PDFs with enormous physical page boxes.
                    factor = min(2.0, 2200 / max(rect.width, rect.height))
                    pix = page.get_pixmap(matrix=fitz.Matrix(factor, factor), clip=rect, alpha=False)
                    crop = {"page": segment.page_index + 1, "box": source_box(page, rect),
                            "data": pix.tobytes("png"), "option_key": target, "source": source}
                    if target == "" and not in_options and not unknown_position:
                        main_figures.append(crop)
                    else:
                        question.extra_figures.append(crop)
                except Exception:
                    question.issues.append("Could not save a detected diagram; compare with the source.")
        # Some image-only answers consist of many disconnected small vector
        # strokes or scan fragments. Existing component detectors can discard
        # every piece. Search only inside an unambiguous, empty option cell;
        # preserve the original pixels and flag the assignment for review.
        if first_option_segment is not None:
            for index in range(first_option_segment, len(question.segments)):
                segment = question.segments[index]
                page = self.doc[segment.page_index]
                page_markers = markers[index]
                rows = []
                for marker in sorted(page_markers, key=lambda item: (item[1].y0, item[1].x0)):
                    if rows and abs(marker[1].y0 - rows[-1][0][1].y0) <= 5:
                        rows[-1].append(marker)
                    else:
                        rows.append([marker])
                for row_index, row in enumerate(rows):
                    row.sort(key=lambda item: item[1].x0)
                    next_top = min((box.y0 for _, box in rows[row_index + 1]), default=segment.rect.y1) if row_index + 1 < len(rows) else segment.rect.y1
                    for column_index, (key, marker) in enumerate(row):
                        option = next((option for option in question.options if option["key"] == key), None)
                        if (not option or option["text"].strip()
                                or any(figure["option_key"] == key for figure in question.extra_figures)):
                            continue
                        right = row[column_index + 1][1].x0 - 3 if column_index + 1 < len(row) else segment.rect.x1
                        cell = fitz.Rect(max(segment.rect.x0, marker.x0 - 3), max(segment.rect.y0, marker.y0 - 3),
                                         right, min(segment.rect.y1, next_top - 3, marker.y0 + 180)) & segment.rect
                        rect = bounded_ink_candidate(page, cell, self.lines[segment.page_index])
                        if not rect:
                            continue
                        try:
                            crop = self._figure_crop_box(segment.page_index, segment, rect) & cell
                            factor = min(2.0, 2200 / max(crop.width, crop.height))
                            pix = page.get_pixmap(matrix=fitz.Matrix(factor, factor), clip=crop, alpha=False)
                            question.extra_figures.append({"page": segment.page_index + 1, "box": source_box(page, crop),
                                                           "data": pix.tobytes("png"), "option_key": key, "source": "option-ink"})
                            question.issues.append("Possible disconnected option diagram detected; check its crop and assignment against the source.")
                        except Exception:
                            question.issues.append("Could not save a possible option diagram; compare with the source.")
        # Likewise, if a referenced diagram has no detected components at all,
        # retain disconnected non-text ink from its stem as an unassigned
        # candidate rather than inventing ownership or silently dropping it.
        if FIGURE_REFERENCE.search(question.text) and not main_figures and not graphic_stems:
            for index, segment in enumerate(question.segments):
                if first_option_segment is not None and index > first_option_segment:
                    continue
                region = fitz.Rect(segment.rect)
                if index == first_option_segment:
                    option_boxes = [rect for _, rect in markers[index]]
                    if not option_boxes:
                        continue
                    region.y1 = min(region.y1, min(rect.y0 for rect in option_boxes) - 3)
                page = self.doc[segment.page_index]
                rect = bounded_ink_candidate(page, region, self.lines[segment.page_index])
                if not rect:
                    continue
                try:
                    crop = self._figure_crop_box(segment.page_index, segment, rect) & region
                    factor = min(2.0, 2200 / max(crop.width, crop.height))
                    pix = page.get_pixmap(matrix=fitz.Matrix(factor, factor), clip=crop, alpha=False)
                    question.extra_figures.append({"page": segment.page_index + 1, "box": source_box(page, crop),
                                                   "data": pix.tobytes("png"), "option_key": None, "source": "stem-ink"})
                    question.issues.append("Possible disconnected stem diagram saved to the unassigned pool; verify it against the source.")
                except Exception:
                    question.issues.append("Could not save a possible stem diagram; compare with the source.")
        if main_figures:
            primary = main_figures[0]
            question.image = (primary["page"], primary["data"])
            question.primary_image_region = {"page": primary["page"], "box": primary["box"]}
            question.extra_figures.extend(main_figures[1:])
        if len(main_figures) > 1:
            question.issues.append("Multiple original diagrams detected; check their assignments against the source.")
        if FIGURE_REFERENCE.search(question.text) and not question.image and not any(f["option_key"] == "" for f in question.extra_figures):
            question.issues.append("A figure is referenced but no question diagram was detected.")
        self._preserve_source_snapshots(question, markers, first_option_segment)
