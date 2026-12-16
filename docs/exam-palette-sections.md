# Subject blocks in the question palette

A 180-question paper is printed in three subjects, so the candidate's palette is
read in three blocks instead of one flat list of 180 numbers:

```
▌ PHYSICS    Q1–45      12/45 answered
   1  2  3 ... 45
▌ CHEMISTRY  Q46–90      8/45 answered
   46 47 ... 90
▌ BIOLOGY    Q91–180    21/90 answered
   91 ... 180
```

Clicking a block header jumps to its first question. The count updates live from
the same palette statuses as the legend (answered / not answered / not visited /
marked for review).

## Where the boundaries come from

1. **The exam's pattern**, when it has one. NTA's NEET (45/45/90) and JEE Main
   (25/25/25) patterns are rows in the database, so the next bulletin is a new
   row rather than a code change. A series test reads the pattern from its
   series; an ordinary exam falls back to the next rule.
2. **The reviewed section label** stored on each question (`ExamQuestion.section`),
   grouped into contiguous runs in printed order.
3. **The known paper shape**, when neither of the above divides the paper: a
   180-question NEET paper is 45/45/90 and a 75-question JEE Main paper is
   25/25/25.

Botany and Zoology are shown to the candidate as one **Biology** block, because
that is how the series is sold; the raw label stays on each question. A paper
that ends up with fewer than two blocks — a single-subject practice test — keeps
the plain grid it always had.

## What it does not change

* Question numbering stays global (`1…180`), matching the printed OMR.
* Question order, shuffling, timers, marks and the security rules are untouched.
* No migration: the palette is built from data that already exists.

The pill row above the question (`Physics / Chemistry / …`) that had no handler
behind it is removed; the palette headers do that job now.
