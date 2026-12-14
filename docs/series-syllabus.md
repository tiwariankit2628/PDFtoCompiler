# One syllabus PDF per test series

Every series can carry **one** syllabus PDF. The founder attaches it when the
series is created (or later, from the series page). A logged-in student of that
exam track sees a "Syllabus — read this before you start" card on the series
page and can read the PDF in the browser or download it, before paying for
anything.

## Founder side

* **Create series** (`/founder/admin/series/create/`) has an optional *Syllabus
  PDF (one per series)* file field. The series and the file are saved together;
  if the file is not a PDF, nothing is created and the error is shown on the
  form.
* **Series page** (`/founder/admin/series/<id>/`) has a *Series syllabus* card:
  the current file's pages, size and upload time, with **Open**, **Download**,
  **Replace** and **Remove**. This works for every series, including ones created
  before this feature existed.
* Both actions are founder-step-up protected, hold the founder lock, and write
  an audit record (`FOUNDER_SERIES_SYLLABUS_ATTACHED` /
  `..._REMOVED`).

Attaching from the command line, for a PDF that already sits on the server:

```bash
python manage.py attach_series_syllabus --list
python manage.py attach_series_syllabus --series 4 --file /var/www/parikshara/shared/aits-syllabus.pdf
python manage.py attach_series_syllabus --series 4 --clear
```

## Student side

Only one place, by design: the series page (`/exams/series/<id>/`). It shows up
when the series is active and has a file — the card is hidden otherwise, so a
series without a syllabus looks exactly as it did before.

* **Read the syllabus** → `GET /exams/series/<id>/syllabus/` (inline PDF).
* **Download syllabus** → `…/syllabus/?download=1` (`Content-Disposition:
  attachment`, filename `<series-title>-syllabus.pdf`).

The founder's *Student view* preview uses the founder copy of the same route, so
the card can be checked before the series is published.

## Rules and limits

| What | Value | Why |
| --- | --- | --- |
| Files per series | 1 (a new upload replaces the old one and deletes it) | One syllabus, no version soup |
| Format | PDF only (`%PDF-` magic checked, then parsed with `pypdf`) | Never a stray image or `.docx` |
| Size | ≤ 20 MB | A syllabus is a few pages, not a booklet |
| Pages | ≤ 80 | Same reason |
| Who can read | Active students of the series' own track, series must be active | Another track, or a logged-out visitor, gets a 404 or a login redirect |

## Storage

The PDF is stored by `series_syllabus_storage` under
`PRIVATE_PRACTICE_ROOT/series-syllabus/` (override with `SERIES_SYLLABUS_ROOT`).
It has no public URL and is never stored under `MEDIA_ROOT`, so a guessed path
cannot fetch it; every read goes through the view that checks the student.

## Deploying this change

```bash
sudo -u parikshara env REPO_URL=https://github.com/tiwariankit2628/PDFtoCompiler.git \
  bash /var/www/parikshara/shared/repo/deploy/deploy.sh origin/arena/993ac4ed-pdftocompiler
```

The migration only adds four nullable/defaulted columns to `exams_testseries`;
existing series keep working with no syllabus and no visible change.
