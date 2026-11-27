"""Local, rule-based extraction of a separate solutions/explanation PDF.

Publishers usually ship two files: the question paper and a solutions PDF. This
module turns the second one into `{question_number: explanation}` without any
network call, LLM or OCR service, and then applies the reviewed text to the
paper's staged questions so the normal publish step copies it into the test.

Design rules:
- text only (a diagram inside a solution is reported, never invented);
- numbers must look like question numbers, not page numbers or years;
- nothing is applied automatically: the founder reviews every text first;
- a published test is never edited by this module.
"""
from __future__ import annotations

import re

MAX_CHARS_PER_SOLUTION = 8000
MAX_QUESTIONS = 500
MAX_PAGES = 80
MAX_BYTES = 20 * 1024 * 1024

# "1." "12)" "Q3:" "Question 4 -" "Ans 5." "Solution 6:"
_HEADING = re.compile(
    r"^\s*(?:(?:q|ques|question)\.?\s*|ans(?:wer)?\.?\s*|sol(?:ution)?\.?\s*|explanation\.?\s*)?"
    r"(\d{1,3})\s*(?:[.)\]:\-–]|\s{2,})",
    re.IGNORECASE,
)
# Headers/footers that add noise but never belong to a solution.
_NOISE = re.compile(
    r"^(?:page\s*\d+(?:\s*(?:of|/)\s*\d+)?|\d+\s*/\s*\d+|solutions?|answer\s*key|"
    r"explanations?|www\.\S+|\S+@\S+|detailed\s+solutions?)\.?$",
    re.IGNORECASE,
)
_TRAILING_PAGE_NUMBER = re.compile(r"\n\s*\d{1,3}\s*$")


class SolutionExtractionError(ValueError):
    """The file is not usable as a solutions PDF."""


def read_pdf_text(data: bytes) -> list[tuple[int, str]]:
    """Return [(page_number, text)] using the same local engine as papers."""
    import fitz  # PyMuPDF, already a dependency

    if not data:
        raise SolutionExtractionError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise SolutionExtractionError("Keep the solutions PDF under 20 MB.")
    try:
        document = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise SolutionExtractionError("That file is not a readable PDF.") from None
    try:
        if document.page_count > MAX_PAGES:
            raise SolutionExtractionError(f"Keep the solutions PDF under {MAX_PAGES} pages.")
        pages = []
        for index in range(document.page_count):
            pages.append((index + 1, document.load_page(index).get_text("text") or ""))
        return pages
    finally:
        document.close()


def _clean(text: str) -> str:
    lines = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line or _NOISE.match(line):
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = _TRAILING_PAGE_NUMBER.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_CHARS_PER_SOLUTION]


def parse_solutions(pages: list[tuple[int, str]]) -> dict[int, str]:
    """Split the PDF text into numbered solutions.

    A heading may repeat (a solution that spans pages); the longest text wins,
    which is the usual sign of the complete block.
    """
    blocks: dict[int, list[str]] = {}
    order: list[int] = []
    current: int | None = None
    for _, page_text in pages:
        for raw in page_text.splitlines():
            line = " ".join(raw.split())
            if not line:
                continue
            match = _HEADING.match(line)
            if match:
                number = int(match.group(1))
                if 1 <= number <= MAX_QUESTIONS:
                    remainder = line[match.end():].strip()
                    if number not in blocks:
                        order.append(number)
                        blocks[number] = []
                    current = number
                    if remainder:
                        blocks[number].append(remainder)
                    continue
            if current is not None:
                blocks[current].append(line)

    parsed: dict[int, str] = {}
    for number in order:
        text = _clean("\n".join(blocks[number]))
        if text:
            parsed[number] = text
    if len(parsed) < 1:
        raise SolutionExtractionError(
            "No numbered solutions were found. Start each solution with its question "
            "number, for example '1.' or 'Q2:'.")
    return parsed


def extract(data: bytes) -> tuple[dict[int, str], int]:
    """Convenience wrapper: bytes -> (mapping, page_count)."""
    pages = read_pdf_text(data)
    return parse_solutions(pages), len(pages)


def solution_rows(paper, parsed: dict[int, str]) -> list[dict]:
    """Join the parsed text with the paper's staged questions, in paper order.

    Existing reviewed text is shown but never silently replaced: the caller
    decides, one row at a time.
    """
    from .models import ExtractedQuestion

    staged = (paper.extracted_questions.filter(include_in_practice=True)
              .exclude(status=ExtractedQuestion.Status.REJECTED)
              .order_by("question_number", "id"))
    rows = []
    used = set()
    for question in staged:
        number = question.question_number
        candidate = parsed.get(number, "")
        used.add(number)
        rows.append({
            "question": question,
            "number": number,
            "parsed": candidate,
            "existing": question.explanation or "",
            "text": question.explanation or candidate,
            "source": "existing" if question.explanation else ("pdf" if candidate else "missing"),
        })
    unmatched = sorted(set(parsed) - used)
    return rows, unmatched


def apply_explanations(paper, entries: list[tuple[int, str]], *, overwrite: bool = False) -> dict:
    """Write reviewed explanations onto staged questions only.

    `entries` is [(staged question pk, text)]. Empty text is ignored; a question
    that already has text is skipped unless `overwrite` is set.
    """
    from .models import ExtractedQuestion

    questions = {question.pk: question for question in
                 paper.extracted_questions.filter(pk__in=[pk for pk, _ in entries])}
    updated = skipped = 0
    for pk, text in entries:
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
    return {"updated": updated, "skipped": skipped}
