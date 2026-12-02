# Page-wise study library (NCERT pages)

A second kind of content besides mock tests: **one printed page, one question**.
The student reads the page as printed and answers the question written for it,
in place, with instant feedback. It is bundled with the paid test series — there
is no separate product to buy and no separate payment flow.

## How the founder adds a chapter

1. **Founder → Page library** (`/founder/library/`).
2. Fill the form: exam track (JEE/NEET), subject, class (11/12), chapter number,
   chapter title, and the chapter PDF (up to 50 MB, one chapter per file).
3. Upload. The server renders every PDF page into a private JPEG
   (`LIBRARY_PAGE_DPI`, default 140 dpi) and stores the page's own text. Nothing
   is sent to a third party; PyMuPDF does the rendering locally.
4. Open the chapter → **Open page** → write the question for that page (four
   choices, one correct). Each save creates a normal question-bank row linked to
   that page, so it can be reused elsewhere later.
5. **Hide from students** while a chapter is half-written; **Show** when ready.
6. **Re-read the PDF** re-renders pages and refreshes the text (page questions
   are kept, they are attached to the page number, not the image).

## What the student sees

- Student sidebar → **NCERT Pages** → chapters of *their* track, grouped by class.
- Chapter → page grid. The first `LIBRARY_FREE_PAGES` pages of every chapter
  (default **3**) are free for any signed-in student; later pages show a lock.
- A locked page never receives its image: the image endpoint returns 404, so the
  paywall cannot be bypassed with the browser's developer tools.
- A readable page shows the page image, the questions and the last answer.

## Who counts as paid

`apps/library/access.py`:

- any **captured payment** for a series on the student's own track, or
- any **complimentary `SeriesAccess`** grant for a series on that track
  (scholarship, partner, support), or
- a founder/staff account (preview).

This is intentionally a *separate* rule from `payments.packs.has_series_access`,
which unlocks exactly one series. A JEE purchase does not unlock the NEET
library.

## Privacy and rights

- Page images live in `PRIVATE_PRACTICE_ROOT`, which has no public URL. They are
  served by a Django view that checks the rule above on every request.
- Only upload material you have the right to publish. Textbook pages are usually
  copyrighted; the tool does not grant a licence. A safe alternative is to put
  your own short notes on the page and keep only the page number as a reference.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `LIBRARY_FREE_PAGES` | `3` | Free sample pages at the start of every chapter |
| `LIBRARY_PAGE_DPI` | `140` | Render resolution (≈150 KB per page at 140 dpi) |

Storage: about 80–120 MB per book. Resizing the page grid or adding questions
does not re-render the PDF, so the cost is paid once per chapter.

## Tests

`DJANGO_SETTINGS_MODULE=config.settings python manage.py test apps.library`
(14 tests: upload, step-up requirement, access rules, locked image, answering).
