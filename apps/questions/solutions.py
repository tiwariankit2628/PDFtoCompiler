"""Local extraction of a separate solutions/explanation PDF.

Publishers ship two files: the question paper and a solutions PDF. Plain text
extraction of the second one is unreliable — a printed solution is full of
stacked fractions, superscripts and two-column worked examples, and the raw
text loses the layout (that is how two different questions' work ended up in
one explanation). So this module does what the question compiler already does:

* find the printed card that holds each numbered solution — a solutions sheet
  draws one bordered card per question, so the card itself is the cut, with its
  border, its colours and its "Trap Alert" band intact and no way to reach the
  neighbouring card;
* fall back to the heading-to-heading region on sheets printed without cards
  (a solution that continues on the next page gets a second cut, stitched under
  the first);
* keep the machine-read text only as a reference and optional caption.

Reading a page card by card also stops working text from being mistaken for a
heading: "12: net gain = 2 ATP", "4) whereas B2 is paramagnetic" or a narrow
"Time: 40 sec" chip are inside a card, never a new solution.

The founder reviews every crop, and only an explicit apply writes anything to
the staged questions. Publishing then copies the crop into the immutable
snapshot, which is what students see under "Step-by-Step Solution".

Nothing here calls a network service, an LLM or an OCR engine.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

MAX_CHARS_PER_SOLUTION = 8000
MAX_QUESTIONS = 500
MAX_PAGES = 80
MAX_BYTES = 20 * 1024 * 1024
MAX_CROP_WIDTH = 1500
MAX_CROP_HEIGHT = 9000
CROP_SCALE = 2.0  # ~144 dpi: sharp enough for fractions, small enough to store

# "1." "12)" "Q3:" "Question 4 -" "Ans 5." "Solution 6:" — a delimiter must be
# followed by whitespace or the end of the line so that decimal values such as
# "2.42 cm" or "2.5 × 10^5 Pa" inside a solution are never mistaken for a heading.
_HEADING = re.compile(
    r"^\s*(?:(?:q|ques|question)\s*\.?\s*|ans(?:wer)?\s*\.?\s*|sol(?:ution)?\s*\.?\s*"
    r"|explanation\s*\.?\s*)?"
    r"(\d{1,3})(?:[.)\]:\-–])(?=\s|$)",
    re.IGNORECASE,
)
# A heading printed without a "Q"/"Ans"/"Solution" prefix must look like a
# heading, not like a line of working: "12: net gain = 2 ATP" and "4) whereas B2
# is paramagnetic" are continuations, not the start of a new solution.
# An answer key row ("1-(3), 2-(1), 3-(4) ...") is a list, not a solution.
_ANSWER_KEY_ROW = re.compile(r"^\s*\d{1,3}\s*[-–.)]\s*\(?\d\)?\s*[,;]")
_HEADING_PREFIX = re.compile(
    r"^\s*(?:q|ques|question|ans|answer|sol|solution|explanation)\s*\.?\s*",
    re.IGNORECASE,
)
_HEADING_SPACED = re.compile(r"^\s*(\d{1,3})\s{2,}(?=\S)")
# Headers/footers that add noise but never belong to a solution.
# Only lines that cannot belong to a solution. Words such as "Solution:" are
# content, not noise, and dropping them would cut the label out of the picture.
# Running headers/footers are found by repetition instead (see extract_blocks).
_NOISE = re.compile(
    r"^(?:page\s*\d+(?:\s*(?:of|/)\s*\d+)?|\d+\s*/\s*\d+|www\.\S+|\S+@\S+)\.?$",
    re.IGNORECASE,
)
_TRAILING_PAGE_NUMBER = re.compile(r"\n\s*\d{1,3}\s*$")


class SolutionExtractionError(ValueError):
    """The file is not usable as a solutions PDF."""


@dataclass
class SolutionBlock:
    """One numbered solution: its machine text and its page cuts."""

    number: int
    text: str = ""
    segments: list[dict] = field(default_factory=list)

    def as_segments_json(self) -> list[dict]:
        return [{"page": int(segment["page"]), "box": [round(value, 2) for value in segment["box"]]}
                for segment in self.segments]


def heading_number(line: str) -> int | None:
    """The question number a line starts a solution with, if it does."""
    stripped = " ".join(line.split())
    if not stripped:
        return None
    if _ANSWER_KEY_ROW.match(stripped):
        return None
    match = _HEADING.match(stripped)
    if match:
        number = int(match.group(1))
        remainder = stripped[match.end():].strip()
        if remainder and not _HEADING_PREFIX.match(stripped):
            first = remainder.lstrip("([{").lstrip()[:1]
            # A printed heading starts with a capital, a digit or a bracket
            # ("(3) 2.42 cm"). A lower-cased word or a symbol ("= 1.8 × 10−3")
            # means this line is wrapped working text, not a new solution.
            if first and first.isascii() and not (first.isupper() or first.isdigit()):
                return None
        return number if 1 <= number <= MAX_QUESTIONS else None
    match = _HEADING_SPACED.match(stripped)
    if not match:
        return None
    number = int(match.group(1))
    if not 1 <= number <= MAX_QUESTIONS:
        return None
    return number


def heading_remainder(line: str) -> str:
    """The text printed on the heading line after the number."""
    stripped = " ".join(line.split())
    for pattern in (_HEADING, _HEADING_SPACED):
        match = pattern.match(stripped)
        if match:
            return stripped[match.end():].strip()
    return ""


def _open(data: bytes):
    import fitz  # PyMuPDF, already a dependency

    if not data:
        raise SolutionExtractionError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise SolutionExtractionError("Keep the solutions PDF under 20 MB.")
    try:
        document = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise SolutionExtractionError("That file is not a readable PDF.") from None
    if document.page_count == 0:
        document.close()
        raise SolutionExtractionError("That PDF has no pages.")
    if document.page_count > MAX_PAGES:
        document.close()
        raise SolutionExtractionError(f"Keep the solutions PDF under {MAX_PAGES} pages.")
    return document


@dataclass
class _Line:
    """One printed text line with its position on the page."""

    page: int
    text: str
    box: list[float]

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]


# A gap wider than this many points, with no text over it, is a column gutter.
GUTTER = 10.0


def _page_lines(page, page_number: int) -> list[_Line]:
    """Every meaningful text line on a page, with its bounding box."""
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = " ".join("".join(span.get("text", "") for span in line.get("spans", [])).split())
            if not text or _NOISE.match(text):
                # Page numbers, running headers and URLs must not stretch a
                # solution's cut down to the bottom of the page.
                continue
            x0, y0, x1, y1 = line.get("bbox", (0, 0, 0, 0))
            if x1 <= x0 or y1 <= y0:
                continue
            lines.append(_Line(page_number, text, [float(x0), float(y0), float(x1), float(y1)]))
    lines.sort(key=lambda item: (round(item.box[1], 1), item.box[0]))
    return lines


def _column_bands(lines: list[_Line], page_width: float, cards: list[list[float]] | None = None) -> list[list[float]]:
    """Split a page into vertical columns using its persistent white gutters.

    Solutions are often printed two-up. Reading order must follow one column
    down and then the next, otherwise two different solutions are interleaved
    and a cut grabs the neighbouring card. Full-width banner lines are left out
    of the measurement so they cannot hide the gutter.
    """
    if cards:
        # The printed cards define the columns exactly: a two-up solutions sheet
        # has one card stack per column, so its card x-ranges are the columns.
        # A full-width banner card is not a column, so drop the outliers first.
        widths = sorted(card[2] - card[0] for card in cards)
        median = widths[len(widths) // 2]
        column_cards = [card for card in cards if (card[2] - card[0]) <= max(median * 1.4, 120)]
        bands: list[list[float]] = []
        for card in sorted(column_cards or cards, key=lambda item: item[0]):
            if bands and card[0] <= bands[-1][1] + 1:
                bands[-1][1] = max(bands[-1][1], card[2])
            else:
                bands.append([card[0], card[2]])
        if bands:
            return bands
    narrow = [line for line in lines if line.width <= page_width * 0.6] or lines
    bands = []
    for line in sorted(narrow, key=lambda item: item.box[0]):
        if bands and line.box[0] <= bands[-1][1] + GUTTER:
            bands[-1][1] = max(bands[-1][1], line.box[2])
        else:
            bands.append([line.box[0], line.box[2]])
    return bands


def _column_index(box: list[float], bands: list[list[float]]) -> int:
    best, best_overlap = 0, -1.0
    for index, (left, right) in enumerate(bands):
        overlap = min(box[2], right) - max(box[0], left)
        if overlap > best_overlap:
            best, best_overlap = index, overlap
    return best


def _inside(outer, inner: list[float], tolerance: float = 2.0) -> bool:
    return (inner[0] >= outer[0] - tolerance and inner[1] >= outer[1] - tolerance
            and inner[2] <= outer[2] + tolerance and inner[3] <= outer[3] + tolerance)


def _card_rects(page) -> list[list[float]]:
    """The printed cards/bordered boxes of a solutions PDF, if it has any.

    Publisher solutions are usually laid out as one shaded card per question.
    Using the card itself as the cut keeps its border, colours and "Trap Alert"
    band intact and can never include the neighbouring solution.
    """
    page_rect = page.rect
    found: list[list[float]] = []
    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect is None:
            continue
        if drawing.get("type") not in ("f", "fs", "s"):
            continue
        box = [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)]
        width, height = box[2] - box[0], box[3] - box[1]
        if width < 100 or height < 30:
            continue
        if width > page_rect.width * 0.92 or height > page_rect.height * 0.75:
            continue
        if not any(_inside(existing, box, 0.5) and (existing[2] - existing[0]) * (existing[3] - existing[1])
                   <= width * height * 1.02 for existing in found):
            found = [existing for existing in found if not _inside(box, existing, 0.5)]
            found.append(box)
    return found


def _clean(lines: list[str]) -> str:
    kept = []
    for raw in lines:
        line = " ".join(raw.split())
        if not line or _NOISE.match(line):
            continue
        kept.append(line)
    text = "\n".join(kept)
    text = _TRAILING_PAGE_NUMBER.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_CHARS_PER_SOLUTION]


def _running_text(document, pages: list[int] | None = None) -> set[str]:
    """Header/footer lines that repeat on most pages and belong to no solution."""
    seen: dict[str, int] = {}
    for page_index in range(document.page_count):
        page = document.load_page(page_index)
        height = page.rect.height
        for line in _page_lines(page, page_index + 1):
            if line.box[3] <= height * 0.10 or line.box[1] >= height * 0.90:
                seen[line.text] = seen.get(line.text, 0) + 1
    return {text for text, count in seen.items() if count >= 3}


def _outermost_cards(page) -> list[list[float]]:
    """The printed cards of a page with their decorations collapsed into one."""
    boxes = sorted(_card_rects(page), key=lambda box: (box[2] - box[0]) * (box[3] - box[1]),
                   reverse=True)
    outer: list[list[float]] = []
    for box in boxes:
        if any(_inside(other, box, 0.5) for other in outer):
            continue
        outer.append(box)
    return outer


def _solution_cards(page, lines: list[_Line]) -> list[list[float]]:
    """The cards that each hold one solution, on the page as printed.

    A title banner, a page frame shared by every solution and the decorative
    boxes inside a solution are not solution cards: using them would cut the
    whole page or half of it. The innermost box that owns a solution wins.
    """
    heading_tops = [line.box[1] for line in lines if heading_number(line.text)]
    first_heading = min(heading_tops) if heading_tops else None
    candidates = [box for box in _card_rects(page)
                  if any(_inside(box, line.box, 1.0) for line in lines)]
    candidates.sort(key=lambda box: (box[2] - box[0]) * (box[3] - box[1]), reverse=True)
    accepted: list[list[float]] = []
    for box in candidates:
        if any(_inside(other, box, 0.5) for other in accepted):
            continue
        inside = [line for line in lines if _inside(box, line.box, 1.2)]
        if not inside:
            continue
        headings = sum(1 for line in inside if heading_number(line.text) is not None)
        full_width = box[2] - box[0] > page.rect.width * 0.7
        if headings == 0 and full_width and first_heading is not None and box[3] <= first_heading:
            continue  # a title banner printed above the first solution
        if headings > 1 and full_width:
            continue  # a frame shared by solutions in both columns
        accepted.append(box)
    return accepted


def _card_columns(cards: list[list[float]]) -> list[list[list[float]]]:
    """Group cards into printed columns, left to right, then top to bottom.

    Cards of a two-up solutions sheet start at two different left edges; a card
    is in the same column as another when their x-ranges overlap. A full-width
    banner is not a column, so it is ignored while grouping.
    """
    columns: list[dict] = []
    for box in sorted(cards, key=lambda item: (item[0], item[1])):
        for column in columns:
            left, right = column["span"]
            overlap = min(right, box[2]) - max(left, box[0])
            if overlap >= min(right - left, box[2] - box[0]) * 0.4:
                column["span"] = (min(left, box[0]), max(right, box[2]))
                column["cards"].append(box)
                break
        else:
            columns.append({"span": (box[0], box[2]), "cards": [box]})
    for column in columns:
        column["cards"].sort(key=lambda item: (round(item[1], 1), item[0]))
    return [column["cards"] for column in columns]


def _card_runs(card: list[float], lines: list[_Line]) -> list[dict]:
    """The solutions printed inside one card, top to bottom.

    Usually a card holds exactly one solution. When it holds several (a sheet
    that shares one box), the card is split on its own headings so that no cut
    can hold two explanations.
    """
    headings = [(index, heading_number(line.text)) for index, line in enumerate(lines)
                if heading_number(line.text) is not None]
    if not headings:
        return [{"number": None, "heading": None, "lines": list(lines),
                 "box": [card[0], card[1], card[2], card[3]]}]
    runs = []
    for position, (index, number) in enumerate(headings):
        end = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        top = card[1] if position == 0 else lines[index].box[1] - 2
        bottom = card[3] if position + 1 >= len(headings) else lines[end].box[1] - 3
        if bottom - top < 3:
            continue
        runs.append({"number": number, "heading": lines[index], "lines": lines[index:end],
                     "box": [card[0], top, card[2], bottom]})
    return runs


def _start_candidate(book: dict, number: int) -> dict:
    """Begin one printed candidate for a question number."""
    candidate = {"texts": [], "boxes": {}}
    book["candidates"].setdefault(number, []).append(candidate)
    return candidate


def _add_run(candidate: dict, run: dict, page_number: int) -> None:
    """Append one printed run's text and cut to a candidate solution."""
    for line in run["lines"]:
        if line is run["heading"]:
            remainder = heading_remainder(line.text)
            if remainder:
                candidate["texts"].append(remainder)
        else:
            candidate["texts"].append(line.text)
    box = candidate["boxes"].setdefault(page_number, list(run["box"]))
    box[0] = min(box[0], run["box"][0])
    box[1] = min(box[1], run["box"][1])
    box[2] = max(box[2], run["box"][2])
    box[3] = max(box[3], run["box"][3])


def _better_candidate(new: dict, old: dict) -> bool:
    """True when a repeated number's later print is the real explanation.

    A sheet can list its answers first ("Q1. Ans: (3)") and print the worked
    solution pages later. The first print is then a stub, not the solution, so
    a later print replaces it — but only when the stub is short and the later
    one is a full explanation. Two genuine solutions to the same number are
    never merged: the first is kept and the collision is reported.
    """
    old_text = _clean(old["texts"])
    new_text = _clean(new["texts"])
    return len(old_text) < 80 and len(new_text) >= 160


def _read_card_page(page, page_number: int, lines: list[_Line], cards: list[list[float]],
                    carry: dict[int, int], book: dict) -> dict[int, int]:
    """Read a page whose solutions are printed inside their own cards."""
    column_cards = [card for card in cards
                    if card[2] - card[0] <= page.rect.width * 0.7] or cards
    next_carry: dict[int, int] = {}
    for column_index, column in enumerate(_card_columns(column_cards)):
        current = carry.get(column_index)
        previous_card = None
        for position, card in enumerate(column):
            inside = sorted((line for line in lines if _inside(card, line.box, 1.2)),
                            key=lambda item: (round(item.box[1], 1), item.box[0]))
            if not inside:
                continue
            # A card without its own heading only continues the solution above
            # it: at the top of a column (a page break) or in a box that
            # touches the previous card (a long solution in two boxes).
            touches = previous_card is not None and card[1] - previous_card[3] <= 2
            continuation = position == 0 or touches
            previous_card = card
            for run in _card_runs(card, inside):
                if run["number"] is not None:
                    if run["number"] in book["candidates"]:
                        # The same number printed again: keep both prints as
                        # separate candidates and report the collision. Merging
                        # them is exactly how one crop swallows another.
                        book["duplicates"].add(run["number"])
                    else:
                        book["order"].append(run["number"])
                    current = _start_candidate(book, run["number"])
                if current is None:
                    continue
                if run["number"] is None and not continuation:
                    continue  # a decoration box, not the rest of a solution
                _add_run(current, run, page_number)
        if current is not None:
            next_carry[column_index] = current
    return next_carry


def _read_flow_page(page, page_number: int, lines: list[_Line], carry: dict[int, int],
                    book: dict) -> dict[int, int]:
    """Read a page without printed cards: headings in column order."""
    bands = _column_bands(lines, page.rect.width)
    by_column: dict[int, list[_Line]] = {}
    for line in lines:
        by_column.setdefault(_column_index(line.box, bands), []).append(line)
    next_carry: dict[int, int] = {}
    for column in sorted(by_column):
        # A solution longer than the column continues at the top of the next
        # page without repeating its heading.
        current = carry.get(column)
        for line in sorted(by_column[column], key=lambda item: (round(item.box[1], 1), item.box[0])):
            number = heading_number(line.text)
            if number is not None:
                if number in book["candidates"]:
                    book["duplicates"].add(number)
                else:
                    book["order"].append(number)
                current = _start_candidate(book, number)
                remainder = heading_remainder(line.text)
                if remainder:
                    current["texts"].append(remainder)
            elif current is None:
                continue
            else:
                current["texts"].append(line.text)
            if current is None:
                continue
            box = current["boxes"].setdefault(
                page_number, [line.box[0], line.box[1], line.box[2], line.box[3]])
            box[0] = min(box[0], line.box[0])
            box[1] = min(box[1], line.box[1])
            box[2] = max(box[2], line.box[2])
            box[3] = max(box[3], line.box[3])
        if current is not None:
            next_carry[column] = current
    return next_carry


def extract_blocks(data: bytes, report: dict | None = None) -> tuple[dict[int, SolutionBlock], int]:
    """Return ({number: block}, page_count) with a page cut for every solution.

    The printed card is the unit: a solutions sheet draws one bordered card per
    question, so its own rectangle is the exact cut — it carries the border,
    its colours and its "Trap Alert" band, and it can never reach into the
    neighbouring solution. Pages printed without cards fall back to reading the
    headings in column order.

    ``report`` (optional) is filled with diagnostics for the review screen:
    question numbers that appear more than once in the PDF.
    """
    document = _open(data)
    try:
        running_text = _running_text(document)
        book: dict = {"order": [], "candidates": {}, "duplicates": set()}
        carry: dict[int, int] = {}
        card_pages = flow_pages = 0
        for page_index in range(document.page_count):
            page = document.load_page(page_index)
            page_number = page_index + 1
            lines = [line for line in _page_lines(page, page_number) if line.text not in running_text]
            if not lines:
                continue
            cards = _solution_cards(page, lines)
            if cards:
                card_pages += 1
                carry = _read_card_page(page, page_number, lines, cards, carry, book)
                # Text printed outside every card is never thrown away: a small
                # card can fall below the size filter, and its solution must
                # still be found.
                outside = [line for line in lines
                           if not any(_inside(card, line.box, 1.2) for card in cards)]
                if any(heading_number(line.text) is not None for line in outside):
                    carry = _read_flow_page(page, page_number, outside, carry, book)
            else:
                flow_pages += 1
                carry = _read_flow_page(page, page_number, lines, carry, book)

        blocks: dict[int, SolutionBlock] = {}
        for number in book["order"]:
            candidates = book["candidates"][number]
            chosen = candidates[0]
            for candidate in candidates[1:]:
                if _better_candidate(candidate, chosen):
                    chosen = candidate
            text = _clean(chosen["texts"])
            cuts = []
            for page_number, box in sorted(chosen["boxes"].items()):
                page = document.load_page(page_number - 1)
                rect = page.rect
                pad = 1.5
                cut = [max(0.0, box[0] - pad), max(0.0, box[1] - pad),
                       min(float(rect.width), box[2] + pad), min(float(rect.height), box[3] + pad)]
                if cut[2] - cut[0] < 4 or cut[3] - cut[1] < 4:
                    continue
                cuts.append({"page": page_number, "box": cut})
            if text or cuts:
                blocks[number] = SolutionBlock(number=number, text=text, segments=cuts)
        if report is not None:
            report["duplicates"] = sorted(book["duplicates"])
            report["card_pages"] = card_pages
            report["flow_pages"] = flow_pages
        if not blocks:
            text = sum(len(document.load_page(index).get_text().strip())
                       for index in range(document.page_count))
            if text < 40 * document.page_count:
                raise SolutionExtractionError(
                    "This solutions PDF has no text layer (it looks like a scan), so the cuts "
                    "cannot be placed. Upload the digital PDF the publisher shared.")
            raise SolutionExtractionError(
                "No numbered solutions were found. Start each solution with its question "
                "number, for example '1.' or 'Q2:'.")
        return blocks, document.page_count
    finally:
        document.close()


def extract(data: bytes) -> tuple[dict[str, str], int]:
    """Compatibility wrapper: bytes -> ({number: text}, page_count)."""
    blocks, pages = extract_blocks(data)
    return {str(number): block.text for number, block in blocks.items()}, pages


def render_crop(data: bytes, segments: list[dict]) -> bytes:
    """Render the given page cuts into one tall PNG (a solution "screenshot")."""
    from PIL import Image

    document = _open(data)
    try:
        images = []
        total = 0
        for segment in segments:
            page_number = int(segment.get("page", 0))
            box = segment.get("box") or []
            if not 1 <= page_number <= document.page_count or len(box) != 4:
                continue
            page = document.load_page(page_number - 1)
            clip = _to_rect(box) & page.rect
            if clip.is_empty or clip.width < 2 or clip.height < 2:
                continue
            pixmap = page.get_pixmap(clip=clip, matrix=_matrix(), alpha=False)
            image = Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
            if image.width > MAX_CROP_WIDTH:
                ratio = MAX_CROP_WIDTH / image.width
                image = image.resize((MAX_CROP_WIDTH, max(1, int(image.height * ratio))), Image.LANCZOS)
            if total + image.height > MAX_CROP_HEIGHT:
                remaining = MAX_CROP_HEIGHT - total
                if remaining < 40:
                    break
                image = image.crop((0, 0, image.width, remaining))
            images.append(image)
            total += image.height
            if total >= MAX_CROP_HEIGHT:
                break
        if not images:
            return b""
        gap = 10
        width = max(image.width for image in images)
        height = sum(image.height for image in images) + gap * (len(images) - 1)
        canvas = Image.new("RGB", (width, height), "white")
        top = 0
        for image in images:
            canvas.paste(image, (0, top))
            top += image.height + gap
        buffer = io.BytesIO()
        canvas.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
    finally:
        document.close()


def _to_rect(box):
    import fitz

    x0, y0, x1, y1 = (float(value) for value in box)
    return fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _matrix():
    import fitz

    return fitz.Matrix(CROP_SCALE, CROP_SCALE)


def blocks_from_record(parsed: dict | None, segments: dict | None) -> dict[int, SolutionBlock]:
    """Rebuild the stored mapping of a SolutionUpload for review and re-render."""
    parsed = parsed or {}
    segments = segments or {}
    numbers = {int(number) for number in list(parsed) + list(segments) if str(number).isdigit()}
    return {number: SolutionBlock(number=number,
                                  text=(parsed or {}).get(str(number), ""),
                                  segments=list((segments or {}).get(str(number), [])))
            for number in sorted(numbers)}


def solution_rows(paper, parsed: dict[int, SolutionBlock]) -> list[dict]:
    """Join the parsed solutions with the paper's staged questions, in paper order.

    The crop is the answer. The machine text is offered as a reference only, so
    an imperfect transcription can never become the student-facing explanation
    unless the founder types it in on purpose.
    """
    from .models import ExtractedQuestion

    staged = (paper.extracted_questions.filter(include_in_practice=True)
              .exclude(status=ExtractedQuestion.Status.REJECTED)
              .order_by("question_number", "id"))
    rows = []
    used = set()
    for question in staged:
        number = question.question_number
        block = parsed.get(number)
        used.add(number)
        has_crop = bool(block and block.segments)
        rows.append({
            "question": question,
            "number": number,
            "parsed": block.text if block else "",
            "has_crop": has_crop,
            "pages": sorted({int(segment["page"]) for segment in block.segments}) if has_crop else [],
            "existing": question.explanation or "",
            "existing_crop": bool(question.solution_image),
            # With a picture available the caption box starts empty: a stale
            # machine transcription must not be re-saved by an untouched form.
            "text": "" if has_crop else (question.explanation or ""),
            "source": "existing" if (question.explanation or question.solution_image)
            else ("pdf" if block else "missing"),
        })
    unmatched = sorted(set(parsed) - used)
    return rows, unmatched


def apply_solutions(paper, texts: list[tuple[int, str]] | None = None,
                    crops: dict[int, bytes] | None = None, *,
                    overwrite: bool = False) -> dict:
    """Write reviewed text and solution crops onto staged questions only.

    A published test is never touched: publishing copies these values into the
    immutable snapshot. Existing text or crop is kept unless `overwrite` is set.
    """
    from django.core.files.base import ContentFile

    from .models import ExtractedQuestion
    from .private_storage import private_practice_storage

    texts = texts or []
    crops = crops or {}
    pks = {pk for pk, _ in texts} | set(crops)
    questions = {question.pk: question for question in
                 paper.extracted_questions.filter(pk__in=pks)}
    updated = skipped = crops_saved = 0
    for pk, text in texts:
        question = questions.get(pk)
        if question is None:
            continue
        text = (text or "").strip()[:MAX_CHARS_PER_SOLUTION]
        if not text:
            continue
        if question.explanation and not overwrite:
            skipped += 1
            continue
        if question.explanation == text:
            continue
        question.explanation = text
        question.save(update_fields=["explanation", "updated_at"])
        updated += 1
    cleared = 0
    if overwrite:
        submitted = {pk for pk, text in texts if (text or "").strip()}
        for pk in crops:
            question = questions.get(pk)
            if question and question.explanation and pk not in submitted:
                # The founder chose "replace" and left the caption empty: the
                # picture is the solution, so a stale transcription must go.
                question.explanation = ""
                question.save(update_fields=["explanation", "updated_at"])
                cleared += 1
    for pk, png in crops.items():
        question = questions.get(pk)
        if question is None or not png:
            continue
        if question.solution_image and not overwrite:
            skipped += 1
            continue
        old_name = question.solution_image.name if question.solution_image else ""
        question.solution_image.save(f"solution_q{question.question_number}_{pk}.png",
                                     ContentFile(png), save=False)
        question.save(update_fields=["solution_image", "updated_at"])
        crops_saved += 1
        if old_name and old_name != question.solution_image.name:
            private_practice_storage.delete(old_name)
    return {"updated": updated, "skipped": skipped, "crops": crops_saved, "cleared": cleared}


def attach_to_published(exam, paper, *, overwrite: bool = False) -> dict:
    """Copy reviewed solutions into an already published series snapshot.

    A published test is immutable for questions, keys and marks. This only adds
    the explanation panel content, and only when the snapshot's question text is
    identical to the staged question, so nothing can land on the wrong question.
    """
    from .private_storage import private_practice_storage

    staged_questions = (paper.extracted_questions.filter(include_in_practice=True)
                        .exclude(status="rejected"))
    snapshots = {}
    for snapshot in exam.questions.exclude(question_text="").only("id", "question_text", "solution_image",
                                                                  "explanation"):
        snapshots.setdefault(" ".join(snapshot.question_text.split()), snapshot)
    attached = captions = skipped = cleared = 0
    changed_explanations: dict[int, str] = {}
    for staged in staged_questions:
        snapshot = snapshots.get(" ".join(staged.question_text.split()))
        if snapshot is None:
            continue
        if staged.solution_image:
            if snapshot.solution_image and not overwrite:
                skipped += 1
            else:
                old_name = snapshot.solution_image.name if snapshot.solution_image else ""
                try:
                    with staged.solution_image.open("rb") as handle:
                        snapshot.solution_image.save(f"solution-{snapshot.pk}.png", handle, save=False)
                except (FileNotFoundError, OSError):
                    continue
                snapshot.save(update_fields=["solution_image"])
                attached += 1
                if old_name and old_name != snapshot.solution_image.name:
                    private_practice_storage.delete(old_name)
        text = (staged.explanation or "").strip()
        if text and (not snapshot.explanation or overwrite):
            snapshot.explanation = text
            snapshot.save(update_fields=["explanation"])
            captions += 1
            changed_explanations[snapshot.pk] = text
        elif overwrite and staged.solution_image and snapshot.explanation and not text:
            # Replace requested and no caption written: the old transcription is
            # wrong by definition, so students keep only the picture.
            snapshot.explanation = ""
            snapshot.save(update_fields=["explanation"])
            cleared += 1
            changed_explanations[snapshot.pk] = ""
    if changed_explanations:
        cleared += _refresh_grading_snapshots(exam, changed_explanations)
    return {"images": attached, "captions": captions, "skipped": skipped, "cleared": cleared}


def _refresh_grading_snapshots(exam, changed: dict[int, str]) -> int:
    """A typed question keeps its own grading-time copy of the explanation.

    New responses are graded with today's value; older ones still carry the
    text that was released when they were graded. Without this refresh a
    corrected caption would be invisible on exactly those questions.
    """
    from apps.exams.models import ExamResponse

    responses = (ExamResponse.objects.filter(exam_question__exam=exam,
                                             exam_question__question_id__in=list(changed))
                 .select_related("exam_question")
                 .only("id", "typed_grading_snapshot", "exam_question__question_id"))
    updated = 0
    for response in responses:
        snapshot = response.typed_grading_snapshot
        if not isinstance(snapshot, dict) or "explanation" not in snapshot:
            continue
        wanted = changed.get(response.exam_question.question_id)
        if wanted is None or snapshot.get("explanation") == wanted:
            continue
        snapshot = dict(snapshot)
        snapshot["explanation"] = wanted
        response.typed_grading_snapshot = snapshot
        response.save(update_fields=["typed_grading_snapshot"])
        updated += 1
    return updated
