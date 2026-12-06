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

## 9. Getting the printed paper into the review screen intact

A real JEE mock (`JEE_Main_2027_Mock_Test_1_Test.pdf`, 6 pages, two columns, 75
questions) exposed four layout defects. All are fixed in
`apps/questions/pdf_layout.py` and covered by
`apps/questions/test_numerical_sections.py`:

| Defect | What happened | Fix |
| --- | --- | --- |
| Integer sections lost the margin vote | Section B prints a blank, not choices, so the page's MCQ group won and Q21–24 / Q46–49 / Q71–75 disappeared. Numbers then looked like they "jump 20 → 25", and the missing text was glued to the last MCQ. | `_recover_gap_questions()` restores a printed label only when it sits on its column's question margin, has its own stem (choices *or* a printed answer blank), and its number fits between the chosen neighbours or continues the sequence by one. Recovered items carry a review note. |
| Full-width heading became an option | `SECTION B — Numerical Value Questions …` spans both columns; each column clip kept half, so option C got "SECTION B — Numerical Value" and option D got "Questions (All 5 Compulsory …". | A line that crosses the gutter and is a whole-line section heading now ends the band above it (`_full_width_lines`), so neither column can absorb it. |
| Printed answer box stored as question text | `Numerical Value: [ ____ ] (Nearest Integer \| +4 / −1)` was part of the stem. | `PRINTED_ANSWER_PROMPT` strips that line before options are parsed. |
| False "numbers jump" warning | A consequence of the dropped labels. | Gone with the recovery; the warning still fires for a genuine gap. |
| A wrapped value became a question | Mock Test 2 prints "... the maximum possible value of a²b³c is" and continues "108." on the next line at the question margin. That line became question 108 between 63 and 64, splitting Statement II away from Statement I and warning "jump 63 → 108" then "backwards 108 → 64". | `_drop_wrapped_sentence_tails` now also rejects a bare number line that sits under an unfinished sentence **and** is far above the paper's own last printed number. A paper that prints "79." on a line above its stem is kept, because 79 is inside the printed range. |

Verification on the real paper (opt-in, the PDF is not committed):

```bash
REG_VERSION_PDF=/path/to/paper1.pdf REG_VERSION_PDF_2=/path/to/paper2.pdf \
  python manage.py test apps.questions.test_numerical_sections
```

Result on both mocks: 75 of 75 numbers, 20 MCQ + 5 integer per subject,
`check_paper_questions` passes, `apply_section_types` finds nothing to repair
and no conflicts. Every other real paper in the workspace (NEET demos, series,
chemistry chapter, practice test) extracts exactly as before, so the fix is
narrow. A mangled question still reaches review as *flagged*, never as
silently valid.

## 10. Old extractions do not fix themselves

Deploying a layout fix does not rewrite rows that were saved by the older
engine: the staged questions keep their old boundaries and the crops that were
rendered from them. A crop spanning a whole section is therefore a *stale row*,
not a new bug.

`QuestionPaperUpload.extractor_version` now records the engine that produced the
rows (`EXTRACTION_ENGINE` in `apps/questions/extractor.py`). The review screen
shows a **Re-extract this PDF** button when the paper's version is older than
the current engine and nobody has reviewed it yet.

`founder:papers/<pk>/re-extract/` (POST):

1. refuses when the test is already published — its snapshot is immutable;
2. refuses when any staged question carries review work (a saved key, a review
   decision, an edit, a note): those rows are deleted or overwritten by nobody;
3. otherwise deletes the staged questions and their crops, resets the paper to
   `pending`, audits the action and queues `extract_founder_series_paper`, with an
   inline run when no broker is available.

Tests: `apps/core/test_paper_reextract.py` (5) — unreviewed rows are cleared and
re-queued, a saved key is preserved, a published test is refused, a student gets
403/404, and the button only appears before review.
