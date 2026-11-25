# Business model (brief)

**In one line:** a self-serve computer-based-test practice platform for Indian JEE and NEET aspirants, where a single administrator publishes a numbered mock-test series and students pay **once per series** (test 1 free) instead of a subscription.

Status: the product, pricing gates and payment wiring are implemented and covered by automated tests, but **Razorpay is test-mode only** and no real money has been collected. Treat the numbers below as the intended model, not a proven one.

## What customers buy

| Customer | Free hook (once per account) | Paid offer |
| --- | --- | --- |
| Student — test series | Test 1 of a series, fully scored with review | Series access set per series, default **₹299**, unlocks tests 2–N |
| Student — PDF practice | First local PDF extraction | ₹299 for 20 more PDF extractions |
| Student — classroom tests | First classroom test start | ₹99 for 20 more test starts |
| Teacher / coaching teacher | First test activation | ₹299 for 20 more 24-hour activations |

Series price is a per-series setting (`TestSeries.price_paise`, admin-editable, default ₹299), so a 16-card series and a 4-card series can be priced differently. Everything else is a one-time pack with non-expiring credits.

## Why this model

- **One-time pricing fits the exam calendar.** A JEE/NEET aspirant buys a series for one season; a monthly subscription is the thing they cancel after the exam. One-time also means no dunning, no failed recurring mandates, no churn dashboard.
- **The free first test is the whole funnel.** It is a real, fully-keyed test with the same CBT interface and review screen, not a demo. A student who scores and reviews test 1 has already seen the product's quality; the paid wall sits exactly where the next test would be.
- **Content is the moat, not the code.** The admin uploads the PDFs, reviews every question and confirms every answer key before publishing. Competitors can copy a UI; they cannot copy a verified paper set with verified keys.
- **Local extraction keeps the marginal cost near zero.** PDFs are processed with local PyMuPDF/Tesseract — no per-page LLM or OCR API bill — so the 200th student of a series costs almost nothing beyond bandwidth, and a low price is still profitable.
- **Two entry points, one platform.** Students arrive directly through the free series test; coaching teachers arrive through classroom tests and bring their batches with them. The same content and review pipeline serves both.

## Cost structure and rough unit economics

| Line | Amount |
| --- | --- |
| Revenue per series sale | ₹299 (price configurable per series) |
| Payment gateway | ~2% + GST on the fee |
| Hosting, database, storage | A single small server is enough at this scale (a few thousand rupees a month) |
| Per-student marginal cost | Storage and bandwidth for images; extraction cost is per PDF upload, not per student |
| Content cost | The admin's own time: upload, review, verify keys per card |

Illustration only: 100 series buyers × ₹299 ≈ ₹29,900, against fixed hosting in the low thousands per month and gateway fees around ₹600–700. Break-even is reached with a few dozen buyers per series, which is why content quality matters more than volume discounts.

## Rules that protect the model (already enforced in code)

- **One attempt per test identity** for series, classroom and private tests: a refresh or disconnect resumes the same attempt, but the same paper cannot be retaken for free. This is what stops one purchase from becoming unlimited practice.
- **Keys are gated.** The student sees their own answers and score after submitting; correct keys and explanations are released on the administrator's setting, so one buyer cannot leak a full answer key mid-series.
- **Purchases are per track and per series.** A JEE purchase does not unlock the NEET series, and changing track does not transfer an entitlement.
- **The admin holds every card** — publish, close, detach, replace, preview, run a trial, and read results. Content can be corrected or withheld without deleting a student's paid history.
- **Everything commercial is audited** and founder actions require the short-lived step-up session.

## What must be true before charging real money

1. **Payments:** move Razorpay from test mode to live keys on a clean production database (live keys are currently rejected by design), and verify one real capture, one failure and one refund end to end.
2. **Legal and tax:** business entity, GST registration as applicable, published refund/cancellation policy, terms and a privacy notice consistent with DPDP consent for student data.
3. **Support path:** what a student gets if a card is delayed, replaced, or a key turns out wrong — the replace/detach rules already allow the content fix; the policy must say so in writing.
4. **Demand check:** 20–30 paying students from the founder's own network at ₹299 is a cheaper validation than any further feature work.

## Main risks

- **Content supply is the bottleneck.** A series is only sellable when its cards are filled and keyed; a half-filled series is a refund request.
- **Answer-key accuracy.** A single wrong key damages trust more than a missing feature; every key passes through human confirmation for this reason.
- **Integrity.** Page-switch warnings are signals, not proof — the model relies on one-attempt-per-test and key gating rather than on proctoring.
- **Concentration.** One administrator means one point of failure for support and publishing; the studio is built so this role is auditable and transferable.
