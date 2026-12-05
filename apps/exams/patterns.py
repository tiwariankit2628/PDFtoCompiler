"""Exam-pattern arithmetic: which question is in which section, and does a paper agree?

Nothing here trusts a PDF layout, a heuristic type or a posted form field. A
pattern declares the paper (numbers, sections, types, marks, answer format); the
extractor's job is to be checked against it.

Why this module exists
----------------------
JEE Main is 75 questions: 20 MCQs and 5 numerical value questions per subject,
every numerical one compulsory, +4 / -1 in both sections, answer rounded to the
nearest integer. The paper a founder uploads is often something else, most often
the pre-2025 90-question paper (20 + 10, attempt any five). Publishing that as a
"2026 pattern" test would teach the wrong paper and burn trust, so a mismatch is
a refusal with a readable reason, never a silent guess.

The mapping is data (``ExamPattern`` / ``PatternSection`` rows), so a new NTA
bulletin is a new row rather than a code change.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# Values match Question.QuestionType and ExtractedQuestion.DetectedType.
MCQ_SINGLE = "mcq_single"
MCQ_MULTIPLE = "mcq_multiple"
NUMERICAL = "numerical"
SUBJECTIVE = "subjective"


class PatternError(ValueError):
    """A pattern or paper violates the declared contract."""


@dataclass(frozen=True)
class SectionPlan:
    order: int
    label: str
    subject: str
    question_type: str
    from_number: int
    to_number: int
    positive_marks: Decimal
    negative_marks: Decimal

    @property
    def numbers(self):
        return range(self.from_number, self.to_number + 1)

    @property
    def count(self):
        return self.to_number - self.from_number + 1

    @property
    def is_numerical(self):
        return self.question_type == NUMERICAL


@dataclass(frozen=True)
class SectionStatus:
    order: int
    label: str
    subject: str
    question_type: str
    expected: int
    found: int
    missing: tuple = ()
    wrong_type: tuple = ()

    @property
    def complete(self):
        return self.found == self.expected and not self.missing and not self.wrong_type


@dataclass(frozen=True)
class PatternReport:
    pattern_name: str
    expected_total: int
    found_total: int
    sections: tuple = ()
    issues: tuple = ()
    duplicates: tuple = ()
    outside: tuple = ()

    @property
    def ok(self):
        return not self.issues

    def blockers(self, limit=8):
        """Readable, ordered reasons. Used verbatim in messages and templates."""
        return list(self.issues[:limit])


@dataclass(frozen=True)
class StagedItem:
    """The only three facts extraction is trusted to report about an item."""
    number: int
    detected_type: str = MCQ_SINGLE
    option_count: int = 0


class PatternLayoutError(ValueError):
    pass


def structure_errors(pattern):
    """Validate a pattern's section map itself: no gaps, no overlaps, exact total."""
    sections = list(pattern.sections.all().order_by("order", "from_number"))
    errors = []
    if not sections:
        return ["This pattern has no sections."]
    covered = {}
    for section in sections:
        if section.from_number > section.to_number:
            errors.append(f"{section.label}: first number is after the last number.")
        for number in range(section.from_number, section.to_number + 1):
            if number in covered:
                errors.append(f"Q{number} is claimed twice ({covered[number]} and {section.label}).")
            covered[number] = section.label
    if pattern.expected_questions:
        missing = [n for n in range(1, pattern.expected_questions + 1) if n not in covered]
        extra = [n for n in covered if n > pattern.expected_questions]
        if missing:
            errors.append(f"{len(missing)} question number(s) belong to no section "
                          f"(first: Q{missing[0]}).")
        if extra:
            errors.append(f"Q{extra[0]} is beyond the declared {pattern.expected_questions} questions.")
    return errors


def section_plan(pattern):
    """Ordered section map, or a PatternError when the pattern itself is broken."""
    errors = structure_errors(pattern)
    if errors:
        raise PatternLayoutError(" ".join(errors))
    return tuple(
        SectionPlan(
            order=section.order, label=section.label, subject=section.subject,
            question_type=section.question_type, from_number=section.from_number,
            to_number=section.to_number, positive_marks=pattern.positive_marks,
            negative_marks=pattern.negative_marks,
        )
        for section in pattern.sections.all().order_by("order", "from_number")
    )


def plan_by_number(pattern):
    """Map every declared question number to its section plan entry."""
    plan = {}
    for section in section_plan(pattern):
        for number in section.numbers:
            plan[number] = section
    return plan


def _type_problem(section, item):
    """Why this detected item does not belong in this declared section, if it does not."""
    kind = item.detected_type or MCQ_SINGLE
    options = item.option_count
    if section.is_numerical:
        if options >= 2:
            # Whatever the label says, printed choices under a numerical section
            # mean the paper and the pattern disagree. Never drop the choices
            # silently: a candidate cannot answer a no-choice question that was
            # printed with options.
            return "has choices, but this section is numerical (no choices)"
        if kind in (NUMERICAL, MCQ_SINGLE):
            # Extraction commonly finds no options for a fill-in-the-blank and
            # labels it a single-correct MCQ. That is consistent with numerical.
            return None
        return f"is detected as {kind}, but this section is numerical"
    if kind == NUMERICAL:
        return "is detected as numerical, but this section is multiple choice"
    if kind == MCQ_MULTIPLE:
        return "is detected as multiple-correct, but this pattern has one correct answer"
    if kind == SUBJECTIVE:
        return "is subjective, which this pattern cannot grade"
    if options != 4:
        return f"has {options} choice(s); a single-correct question needs 4"
    return None


def check_questions(pattern, items):
    """Compare the uploaded paper with the declared pattern.

    ``items`` are ``StagedItem`` records, one per extracted question. Only what
    extraction actually knows is used: the printed number, the detected type and
    the number of parsed options. Keys are never inspected here.
    """
    plan = section_plan(pattern)
    expected_total = pattern.expected_questions
    items = list(items)
    numbers = [item.number for item in items]
    duplicates = sorted({number for number in numbers if numbers.count(number) > 1})
    outside = sorted({number for number in numbers if number < 1 or number > expected_total})

    by_number = {}
    for item in items:
        by_number.setdefault(item.number, item)

    issues = []
    section_statuses = []
    statuses = {}
    for section in plan:
        found = 0
        missing = []
        wrong = []
        for number in section.numbers:
            item = by_number.get(number)
            if item is None:
                missing.append(number)
                continue
            found += 1
            problem = _type_problem(section, item)
            if problem:
                wrong.append((number, problem))
        statuses[section.order] = (missing, wrong)
        section_statuses.append(SectionStatus(
            order=section.order, label=section.label, subject=section.subject,
            question_type=section.question_type, expected=section.count, found=found,
            missing=tuple(missing), wrong_type=tuple(number for number, _ in wrong),
        ))

    if duplicates:
        issues.append("Question number(s) repeated: " + ", ".join(f"Q{n}" for n in duplicates[:10]) + ".")
    if outside:
        issues.append("Question number(s) outside the 1-" + str(expected_total) + " pattern: "
                      + ", ".join(f"Q{n}" for n in outside[:10]) + ".")
    missing_total = sum(len(status.missing) for status in section_statuses)
    if missing_total:
        issues.append(f"{missing_total} question(s) were not extracted; every number 1-{expected_total} is required.")
    for status in section_statuses:
        if status.wrong_type:
            issues.append(f"{status.label}: " + "; ".join(
                f"Q{number} {problem}" for number, problem in statuses[status.order][1][:4]) + ".")

    # The single most common wrong upload: the pre-2025 JEE Main paper.
    if expected_total == 75 and len(numbers) >= 88:
        issues.insert(0, "This looks like the pre-2025 JEE Main paper (90 questions: 20 MCQs + 10 numerical "
                         "per subject, any five numerical attempted). Use the 75-question 2025-onward pattern "
                         "or fix the numbering before publishing.")

    return PatternReport(
        pattern_name=pattern.name, expected_total=expected_total, found_total=len(items),
        sections=tuple(section_statuses), issues=tuple(issues), duplicates=tuple(duplicates),
        outside=tuple(outside),
    )


def check_paper_questions(pattern, questions):
    """check_questions() for staged ``ExtractedQuestion`` rows."""
    items = [
        StagedItem(number=question.question_number,
                   detected_type=question.detected_type,
                   option_count=len(question.options) if isinstance(question.options, list) else 0)
        for question in questions
    ]
    return check_questions(pattern, items)


def integer_key_problems(pattern, questions, keys):
    """Numerical keys must be whole numbers when the pattern asks for integers.

    JEE Main publishes the answer rounded to the nearest integer, and a candidate
    can only enter an integer. A key of 2.5 would make a correct candidate wrong,
    so it is refused at publication instead of being rounded away silently.
    """
    if pattern.answer_format != "integer":
        return []
    plan = plan_by_number(pattern)
    problems = []
    for question in questions:
        section = plan.get(question.question_number)
        if section is None or not section.is_numerical:
            continue
        key = keys.get(question.question_number)
        if key in (None, ""):
            continue
        try:
            value = Decimal(str(key).strip())
        except (InvalidOperation, ValueError):
            problems.append(f"Q{question.question_number}: the key '{key}' is not a number.")
            continue
        if value != value.to_integral_value():
            problems.append(f"Q{question.question_number}: the key {value} is not a whole number; "
                            "this pattern accepts the nearest integer only.")
    return problems


def apply_section_types(pattern, questions):
    """Set each staged question's type from the declared section.

    Extraction is conservative on purpose: a numerical question with no parsed
    options is often labelled single-correct. The pattern is authoritative for
    the type, so this corrects the label. It never deletes text or options — a
    contradiction is flagged for a human instead, because deleting content to fit
    a pattern would destroy the only copy of a question.
    """
    applied, flagged = [], []
    plan = plan_by_number(pattern)
    for question in questions:
        section = plan.get(question.question_number)
        if section is None:
            continue
        changed = []
        if question.detected_type != section.question_type:
            question.detected_type = section.question_type
            changed.append("detected_type")
            if section.is_numerical and question.options:
                question.is_flagged = True
                question.flag_reason = ("Section is numerical, but choices were extracted. "
                                        "The type was set by the pattern; check the key.")
                changed.append("is_flagged")
                flagged.append(question.question_number)
        if changed:
            question.save(update_fields=changed)
            applied.append(question.question_number)
    return applied, flagged


def exam_pattern_problems(exam, pattern):
    """Does a published exam still match its pattern? Checks the stored snapshot.

    Used by readiness checks so an inconsistent paper is never put on sale, even
    if it was published before the pattern was introduced.
    """
    plan = section_plan(pattern)
    by_number = {number: plan_entry for plan_entry in plan for number in plan_entry.numbers}
    items = list(exam.exam_questions.select_related("question").order_by("order"))
    problems = []
    if len(items) != pattern.expected_questions:
        problems.append(f"The test has {len(items)} questions; the pattern has {pattern.expected_questions}.")
    for index, item in enumerate(items, 1):
        expected = by_number.get(index)
        if expected is None:
            problems.append(f"Question {index} has no section in the pattern.")
            continue
        if (item.section or "") != expected.label:
            problems.append(f"Question {index} is in '{item.section or 'General'}'; expected '{expected.label}'.")
        if item.question.question_type != expected.question_type:
            problems.append(f"Question {index} is {item.question.question_type}; expected {expected.question_type}.")
        if item.positive_marks != expected.positive_marks or item.negative_marks != expected.negative_marks:
            problems.append(f"Question {index} is marked {item.positive_marks}/{item.negative_marks}; "
                            f"the pattern says {expected.positive_marks}/{expected.negative_marks}.")
    if exam.answer_format != pattern.answer_format:
        problems.append(f"The test accepts {exam.answer_format} answers; the pattern is {pattern.answer_format}.")
    return problems[:12]
