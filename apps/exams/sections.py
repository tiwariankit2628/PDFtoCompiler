"""Subject blocks for the question palette.

A candidate sitting a 180-question paper thinks in subjects, not in a flat list
of 180 numbers. The palette therefore groups questions the way the paper is
printed: Physics, Chemistry, Biology.

Boundaries come from the exam's own published pattern when it has one (NTA's
NEET and JEE patterns are rows in the database, so the next bulletin is a new
row, not a code change). A paper without a pattern falls back to the reviewed
section label stored on each question, grouped into contiguous runs.

Botany and Zoology are shown to the candidate as one **Biology** block, because
that is how the series is sold; the raw label stays on each question, and both
of the paper's own blocks still sit inside the same ranges.
"""
from __future__ import annotations

# Paper vocabulary → what the candidate sees. Unknown labels are left alone, so
# a founder's own section name ("Reasoning") is displayed rather than swallowed.
SUBJECT_GROUPS = {
    "physics": "Physics",
    "chemistry": "Chemistry",
    "botany": "Biology",
    "zoology": "Biology",
    "biology": "Biology",
    "mathematics": "Mathematics",
    "maths": "Mathematics",
    "math": "Mathematics",
}

# Palette accent per subject, shared with the printed syllabus and the site.
SUBJECT_COLOURS = {
    "Physics": "#2f6fb3",
    "Chemistry": "#b4346a",
    "Biology": "#2f7d4f",
    "Mathematics": "#c2701a",
}


def subject_group(label):
    """The palette label for a raw section/subject name, or None if unusable."""
    if not label:
        return None
    cleaned = str(label).strip()
    if not cleaned or cleaned.lower() == "general":
        return None
    return SUBJECT_GROUPS.get(cleaned.lower(), cleaned)


def exam_pattern(exam):
    """The pattern this paper was built from, if there is one.

    A pattern belongs to the series (NTA's numbering is a property of the paper,
    not of one sitting), so a series test reads it from its slot. An ordinary
    exam carries only the pattern's name snapshot, and falls back to labels.
    """
    pattern = getattr(exam, "pattern", None)
    if pattern is not None:
        return pattern
    slot = getattr(exam, "series_slot", None)
    series = getattr(slot, "series", None) if slot else None
    return getattr(series, "pattern", None)


# The printed order of the two papers Parikshara sells, used only when a paper
# carries no pattern and no useful labels: a 180-question NEET paper is Physics
# 1-45, Chemistry 46-90, Biology 91-180 by construction, and a 75-question JEE
# Main paper is 25-25-25. The founder can always attach the pattern to override.
KNOWN_PAPERS = {
    ("neet", 180): [(1, 45, "Physics"), (46, 90, "Chemistry"), (91, 180, "Biology")],
    ("jee_main", 75): [(1, 25, "Physics"), (26, 50, "Chemistry"), (51, 75, "Mathematics")],
    ("jee", 75): [(1, 25, "Physics"), (26, 50, "Chemistry"), (51, 75, "Mathematics")],
}


def _known_paper_ranges(exam, total):
    target = getattr(exam, "target_type", "") or ""
    return KNOWN_PAPERS.get((str(target).lower(), total), [])


def _pattern_ranges(exam):
    pattern = exam_pattern(exam)
    if pattern is None:
        return []
    return [(section.from_number, section.to_number, section.subject)
            for section in pattern.sections.all().order_by("order", "from_number")]


def _label_runs(entries):
    """Contiguous runs of the same subject label, in paper order."""
    runs = []
    for order, raw in entries:
        label = subject_group(raw)
        if label is None:
            continue
        if runs and runs[-1][2] == label and runs[-1][1] + 1 >= order:
            runs[-1][1] = max(runs[-1][1], order)
            continue
        runs.append([order, order, label])
    return [(start, end, label) for start, end, label in runs]


def palette_sections(exam, entries):
    """Blocks for the palette: [{label, from, to, count}], or [] for a flat grid.

    `entries` is (order, raw section label) for every question in the attempt,
    in printed order. Returning an empty list means "one flat grid", which is
    what a single-subject practice test should keep looking like.
    """
    orders = [order for order, _ in entries]
    if len(orders) < 2:
        return []
    low, high = min(orders), max(orders)

    candidates = _pattern_ranges(exam) or _label_runs(entries)
    if len(candidates) < 2:
        candidates = _known_paper_ranges(exam, len(orders)) or candidates
    if len(candidates) < 2:
        return []

    blocks = []
    for start, end, raw_subject in candidates:
        first, last = max(start, low), min(end, high)
        if first > last:
            continue
        label = subject_group(raw_subject)
        if label is None:
            continue
        count = sum(1 for order in orders if first <= order <= last)
        if not count:
            continue
        if blocks and blocks[-1]["label"] == label and first <= blocks[-1]["to"] + 1:
            blocks[-1]["to"] = max(blocks[-1]["to"], last)
            blocks[-1]["count"] += count
        else:
            blocks.append({"label": label, "from": first, "to": last, "count": count})

    # One block is not a division; the plain grid already says that.
    if len(blocks) < 2:
        return []
    return blocks
