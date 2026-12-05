# JEE series import — how a paper becomes a published test

What this describes is built and tested. Numbers are the ones NTA publishes for
the 2026 cycle; a new bulletin is a new `ExamPattern` row, not a code change.

## 1. The pattern is data, not code

`ExamPattern` + `PatternSection` (seeded by migration `0021`):

| Section | Numbers | Type |
|---|---|---|
| Physics — Section A | 1–20 | single correct, 4 choices |
| Physics — Section B | 21–25 | numerical, no choices |
| Chemistry — Section A | 26–45 | single correct |
| Chemistry — Section B | 46–50 | numerical |
| Mathematics — Section A | 51–70 | single correct |
| Mathematics — Section B | 71–75 | numerical |

75 questions · 180 minutes · +4 / −1 in both sections · integer answer, rounded
by the candidate to the nearest whole number · total 300 marks.

A second row seeds NEET 2026 (180 questions, four subjects, no numericals) so the
same machinery is not JEE-only.

## 2. Why the pattern exists at all

Extraction cannot be trusted with three things, and the pattern supplies all
three from data instead of a guess:

1. **Which section a question belongs to.** Layout inference is the least
   reliable part of PDF parsing; a printed number is exact.
2. **Whether a question has choices.** A fill-in-the-blank often parses as a
   single-correct MCQ with zero options. The pattern says which is which.
3. **How many questions the paper has.** Counting is what models get wrong; the
   pattern states 75 and the paper is checked against it.

## 3. Publishing gate

On publish (founder review screen and the older admin slot screen), the server
re-reads the staged rows and:

- refuses duplicates, missing numbers, numbers beyond 75, and any number outside
  a declared section;
- refuses choices under a numerical section, and a numerical under a Section A;
- refuses a section with fewer than four parsed choices;
- names a pre-2025 paper by its real shape (90 questions) instead of importing it;
- refuses a decimal key in an integer paper (`2.5` cannot be an answer);
- keeps the existing rule that every question has a human-confirmed key.

A refusal is a message with a reason, never a silent repair. `slot_content_ready`
also re-checks the published snapshot, so a paper that drifts out of its pattern
stops being sellable.

## 4. Section assignment at publication

`_copy_reviewed_questions(..., plan=...)` writes the declared section label,
subject, question type and marks onto the snapshot. A numerical section creates
no option rows even when the extractor produced some: a numerical question graded
against a choice cannot be answered.

## 5. Screens

- **Series form** — pick the exam pattern (optional, refused if the track differs).
- **Series detail** — shows the pattern, or warns that papers are published
  unchecked.
- **Paper review** — a per-section table (expected / found / missing / wrong type),
  the blocking reasons, and one button: *Set question types from the pattern*.
  That button sets types only; a contradiction is flagged for a human, because
  deleting content to fit a pattern would destroy the only copy of a question.

## 6. Integer answers, enforced twice

- Browser: integer papers get `inputmode="numeric"`, a whole-number hint and a
  client-side pattern, so a candidate sees the problem immediately.
- Server: `apply_typed_response` reads `Exam.answer_format` from the stored exam
  and refuses `2.5` with "Enter a whole number". A modified client cannot store a
  decimal in an integer paper. `0` is a recorded answer; an empty field is
  unattempted and scores nothing.

## 7. Tests (`apps/exams/test_jee_pattern.py`, 23 tests)

Structure (75 in six sections, boundaries, overlap/gap detection) · complete paper
passes · missing question named in its section · duplicate refused · choices under
a numerical section refused · three-choice question refused · 90-question paper
named as legacy · numerical without options accepted · decimal key refused ·
integer input accepted/refused · empty vs zero · apply-types endpoint (founder
only: a student gets 403) · a five-question paper cannot be published as a
75-question test · published exam checked against its pattern.

## 8. Not built yet (deliberately)

1. **Structured import** — a JSON/CSV bundle from authored questions, so a paper
   never has to be parsed at all. This is the fastest path to 16 tests.
2. **Bulk review queue** — accept all clean questions in one click with keyboard
   navigation. The pattern report already gives the signal; the click is missing.
3. **Legacy 90-question pattern** — needs a per-section attempt cap and a palette
   lock after five numerical answers. Not needed unless pre-2025 papers are sold.
