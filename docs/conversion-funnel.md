# Conversion funnel: from "looks interesting" to "series bought"

The paid unit is a **test series**. A visitor must be able to see the product,
believe it is real, and pay without ever being told something untrue. Every
student-facing step below is served by the same server-side rules, so the
marketing copy can never promise more than the code grants.

## The path

1. **Landing page** (`/`) — hero has *See the live test series*; navbar and
   footer link to `/test-series/`.
2. **Public catalogue** (`/test-series/`, no login) — every active series that
   has at least one *ready* test. Cards show the real counts (tests, questions,
   minutes), the real price, and "N FREE TEST" when the series has one.
   A series with no ready test is not listed at all — no empty shells.
3. **Public series page** (`/test-series/<id>/`) — the test table with each
   test's duration, question count and whether it is free, plus what is included
   (reviewed keys, solutions, the page-wise NCERT library and its page count),
   the one-time price, "no subscription", and a single clear call to action:
   *Create a free account* for visitors, *Unlock this series* for students.
   For SEO/sharing it carries description + Open Graph tags and a canonical URL.
4. **Free test** — slot 1 of every series is free, so a new student can feel the
   exam interface and read their own review before paying anything.
5. **Result of the free test** (`exams/classroom/result.html`) — the honest
   moment to ask: the page shows the score first, then one card: *"You just
   finished the free test. The rest of the series is ₹X."* with the number of
   remaining tests and a link to the series page. It never unlocks anything.
6. **Series page in the dashboard** — the unlock card repeats the price, what
   the payment includes (all published tests, keys, solutions, the NCERT library
   page count), and the terms checkbox.
7. **Checkout** (`payments:series_start`) — the server re-reads the price from
   the database, rejects a client-supplied `expected_price_paise` that does not
   match (with a "price changed" warning, no order created), locks the user row,
   requires a student account on the same track with a verified email, and only
   a **captured** `PackPayment` produces a `CreditGrant` / `SeriesAccess`.

## What stays true (the security line)

- Prices, test counts and library sizes come from the database, never from the
  template or the client.
- Public pages expose counts, titles of already-published tests, price and
  free-test promise only: no question text, no options, no keys, no PDFs, no
  candidate data (`apps/exams/test_series_public.py` asserts this).
- A draft/inactive series is a 404 and is not listed; a series whose tests are
  not ready is hidden, so no one can buy something they cannot open.
- Test-mode payments and `is_test` grants never unlock real access.
- The post-result upsell is shown only to the candidate on their own attempt,
  only for a priced series they do not yet own; it grants nothing by itself.

## Founder checklist before a series can sell

- Series is active, has a price in paise (`price_paise`) and `free_test_count`
  is at least 1.
- At least one paid slot has a ready exam with confirmed keys — otherwise the
  series is not on sale and the public page only offers the free test.
- The NCERT library chapters for that track are uploaded; the public page then
  quotes the real page count in the offer.

## Files

- `apps/exams/series_public.py` — public catalogue and series page.
- `templates/exams/public_series_catalog.html`, `templates/exams/public_series_detail.html`.
- `apps/exams/views_analytics.py` — `_series_upsell` for the post-free-test card.
- `templates/exams/classroom/result.html` — the upsell card.
- `templates/exams/series.html` — dashboard unlock card copy.
- `apps/exams/test_series_public.py` — 12 tests for listing, hiding and leak-safety.

## Where to look (local `runserver`)

| What | URL | Login? |
| --- | --- | --- |
| Public catalogue | `/test-series/` | no |
| One public series page | `/test-series/<series id>/` | no |
| Landing page (new hero + pricing links) | `/` | no |
| Student series list | `/exams/series/` (sidebar: "JEE/NEET Test Series") | student |
| Result after the free test (upsell card) | `/exams/result/<attempt uuid>/` | that student |
| Page-wise NCERT library | `/library/` (sidebar: "NCERT Pages") | student |
| Founder series authoring | `/founder/series/` | founder |
| Founder library upload | `/founder/library/` | founder |

The series id is the number in the founder URL: `/founder/series/3/` is
`/test-series/3/` in public.

An empty `/test-series/` means no series is *ready*: it needs `is_active`, at
least one published slot whose keys are confirmed, and (to be on sale) a price.
The founder series page lists the exact blockers under "Why students cannot buy
this series yet".
