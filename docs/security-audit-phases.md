# Security audit — Phases 1–6 (implementation report)

**Scope:** whole repository (`apps/`, `config/`, `templates/`, `static/js`, `deploy/`,
`tools/`), branch `arena/f58fd237-pdftocompiler`.
**Method:** manual review of every view, form, upload path, template, management
command and settings block; `git log -S` scans for committed secrets;
`pip-audit`; Django's `check --deploy`; `deployment_check`; the regression suite.
**Companion document:** [`security-audit-deploy.md`](security-audit-deploy.md)
carries the earlier 20-point review (SQLi, XSS, CSRF, IDOR, RBAC, secrets, tokens,
deps, source maps). This file covers the six phases requested afterwards and only
records what *changed* since.

Severity: **Critical** = full compromise · **High** = data exposure or privilege
escalation · **Medium** = limited impact / needs a precondition · **Low** = hygiene.

Status: **FIXED** (code changed here) · **PASS** (already correct, evidence given)
· **N/A** (control does not apply) · **MANUAL** (needs infrastructure, not code).

---

## 0. Architecture in one screen

| Layer | What is used |
| --- | --- |
| Framework | Django 5.2 (server-rendered templates, no SPA, no public JSON API) |
| Apps | `accounts`, `core`, `exams`, `library`, `payments`, `questions` |
| Database | SQLite in development, PostgreSQL in production (`psycopg`), ORM only |
| Auth | Django sessions + `User` model; Google OpenID Connect (`google-auth`); founder console with TOTP step-up (`cryptography`/Fernet) |
| Passwords | Argon2id first, PBKDF2 for legacy hashes |
| Frontend | Django templates + Bootstrap 5, small vanilla JS, no build step, no client-side secrets |
| Files | PDFs parsed with PyMuPDF locally; OCR with Tesseract; uploads under `MEDIA_ROOT` / `PRIVATE_PRACTICE_ROOT` |
| Async | Celery + Redis for long extractions (falls back to eager in development) |
| Mail | Gmail SMTP + App password (free tier), daily budget flag |
| Payments | Razorpay; HMAC-verified webhook; test mode isolated from real access |
| Serving | gunicorn + WhiteNoise, nginx/Caddy in front (`deploy/`) |

There is **no public REST/GraphQL surface**: every state change is a CSRF-protected
Django form post, which is why several API-shaped checks are N/A.

---

## 1. Rate limiting & brute force

| # | Finding | Severity | Status |
| --- | --- | --- | --- |
| 1.1 | Login is limited per identity **and** per address; signup, verification resend, password reset and PDF upload are limited too | — | **PASS** (`apps/core/throttle.py`, `apps/accounts/views.py:106`) |
| 1.2 | The wait after the limit was a flat "window" value, so a script that kept knocking learned nothing and slowed nothing | **Medium** | **FIXED** |
| 1.3 | Thresholds were settings but backoff/upload caps were not tunable from `.env` | Low | **FIXED** |
| 1.4 | No permanent lockout exists (window expires); now the wait grows instead | — | **PASS** |

**Patch 1.2 / 1.3**
* `apps/core/throttle.py` — `backoff_seconds()` (base × 2^n, capped),
  `retry_after()` and `penalise()` (counts the blocked attempt so the next wait
  is longer). A silly exponent is capped before shifting, so a crafted value
  cannot hang a worker.
* `config/settings.py` — `THROTTLE_BACKOFF_BASE` (5 s), `THROTTLE_BACKOFF_MAX`
  (900 s), all `THROTTLE_*` windows already were env-driven.
* Login, signup, reset, resend and both upload endpoints now answer `429` with a
  **growing `Retry-After`** and a human message ("try again in about N minute(s)").
* `deployment_check` gains a row that fails if `base < 1` or `max < base`.

**Where it can still be weak — MANUAL:** the counter lives in Django's cache. With
more than one gunicorn worker a `LocMemCache` counts per process; production must
use Redis or the database cache (`deployment_check` warns about exactly this).
Behind a proxy, `TRUST_PROXY_HEADERS=False` means everyone shares the proxy's IP —
set it only when the proxy strips client-supplied `X-Forwarded-For`.

---

## 2. Input validation & data protection

| # | Finding | Severity | Status |
| --- | --- | --- | --- |
| 2.1 | SQL injection | — | **PASS** — ORM only; two raw calls, both constant SQL (`apps/core/views.py:247`, `smoke_test.py:48`) |
| 2.2 | NoSQL injection | — | **N/A** — no document database, no user-supplied query documents |
| 2.3 | XSS | — | **PASS** — templates auto-escape; the two JSON blobs now go through `json_script` (`views_analytics.py`, `result_detail.html`) |
| 2.4 | Command injection | — | **PASS** — every `subprocess.run` takes an argument list, no `shell=True` (`extractor.py:134`, `mineru_extractor.py:334`, `deployment_check.py`) |
| 2.5 | Mass assignment | — | **PASS** — no `fields = "__all__"` in any `ModelForm`; every form names its fields |
| 2.6 | Server-side validation of every upload | — | **PASS** — size, extension, magic bytes (`%PDF-`) and a real parse (`forms.py:123-147`, `practice_forms.py:44-62`, `founder_views.py:29`) |
| 2.7 | The PDF rejection echoed the parser's own exception text to the user (internal library names, byte offsets) | Low | **FIXED** |
| 2.8 | CSRF | — | **PASS** — middleware on; single `@csrf_exempt` is the HMAC-verified Razorpay webhook |

**Patch 2.7:** `apps/questions/forms.py` now logs the parser failure
(`logger.warning(..., exc_info=True)`) and shows one plain sentence. Error text is
no longer a side channel.

---

## 3. Secrets & environment

| # | Check | Result |
| --- | --- | --- |
| 3.1 | Hardcoded keys/tokens/passwords in code, templates, JS | **PASS** — pattern scan finds none; the only literals are the Razorpay **public** `key_id` injected at render time from settings |
| 3.2 | Secrets in templates or client bundles | **PASS** — no key, token or password is rendered; no build step exists |
| 3.3 | `.env` ignored by git | **PASS** — `.gitignore` ignores `.env`, `.env.*`, `media/`, `private_practice/`; only `.env.example` is tracked |
| 3.4 | Git history scan (`AIza`, `sk-ant`, committed `.env`, PEM markers) | **PASS** — no hit in any commit |
| 3.5 | `seed_admin` demo credentials | **PASS (fixed earlier)** — random passwords, printed once, `DEBUG`-only |
| 3.6 | Default `SECRET_KEY` in the repository | **PASS by design, MANUAL to rotate** — the built-in value only ever loads when `DEBUG` is on; `deployment_check` fails a live run that still uses it |

**MANUAL:** rotate anything that was ever pasted in chat, and treat the Gmail App
password and Razorpay keys as secrets from the day the site is public. Losing
`FOUNDER_TOTP_ENCRYPTION_KEY` locks the founder area; back it up separately.

---

## 4. Dependencies

* `pip-audit -r requirements.txt` → **"No known vulnerabilities found"**.
* Earlier in this work: `cryptography` was pinned at 46.0.7 with 4 advisories
  (`PYSEC-2026-3552/53/54`, `GHSA-537c-gmf6-5ccf`); now `cryptography>=50,<51`.
* Added `argon2-cffi>=23.1` for Argon2id hashing.
* No package was replaced and no major upgrade was taken beyond the security fix
  above; the suite passes on the pinned range (Django 5.2.x, PyMuPDF 1.24+).
* Frontend vendors are checked in (`static/vendor/*`), so no npm supply chain; the
  `.map` files were removed earlier so sources are not published.

---

## 5. Error handling & information leakage

| # | Finding | Severity | Status |
| --- | --- | --- | --- |
| 5.1 | Production showed Django's bare text pages for 400/403/404/500, with no way to tell a real outage from a stale link | Low | **FIXED** |
| 5.2 | No `LOGGING` block: with `DEBUG=False` request errors went nowhere (no `ADMINS` configured), and with `DEBUG=True` Django printed every SQL statement **with its parameters** — emails, answer keys and reset tokens into the log | **Medium** | **FIXED** |
| 5.3 | `DEBUG` defaults to `True` (safe for a fresh clone, dangerous if copied to a server) | Low | **PASS** — the go-live check refuses it, and the dev banner explains |
| 5.4 | Sentry attaches no PII (`send_default_pii=False`) and only loads when a DSN is set | — | **PASS** |

**Patch 5.1:** `apps/core/views.py` gains `error_400/403/404/500`; `config/urls.py`
registers `handler400/403/404/500`; `templates/errors/{400,403,404,500}.html`
share a small shell. They query **no** database (a 500 is often a database outage),
set `Cache-Control: no-store` and `X-Robots-Tag: noindex`, and never echo an
exception, a path or SQL.

**Patch 5.2:** `config/settings.py` defines `LOGGING` — one stderr handler for
systemd, root level from `LOG_LEVEL`, `django.request` at ERROR, `django.security`
at WARNING, and `django.db.backends` **silenced** so parameters never reach a log.

---

## 6. File uploads

| # | Control | Status |
| --- | --- | --- |
| 6.1 | Extension allow-list (`.pdf`, image types) | **PASS** |
| 6.2 | Magic bytes (`%PDF-`) before saving | **PASS** (`founder_views.chapter_pdf_problem`) |
| 6.3 | Real content parse before use (PyMuPDF, Pillow) | **PASS** |
| 6.4 | Size ceiling | **PASS → FIXED to be configurable** |
| 6.5 | Server-generated filenames (storage `get_valid_name`/`upload_to`) | **PASS** — user filenames are never used as paths |
| 6.6 | Storage outside the web root; private serving with `no-store` | **PASS** — `PRIVATE_PRACTICE_ROOT`, `_private_file_response` (`practice_views.py:110`) |
| 6.7 | Uploaded files cannot execute | **PASS** — nothing in the upload path is importable or served as code; static files are collected separately |
| 6.8 | Malware scanning | **N/A / documented** — no free scanning service; the app parses PDFs with a memory-safe library inside a size cap, and uploads are never served to other users as-is |

**Patch 6.4:** `MAX_UPLOAD_PDF_MB` (25), `MAX_LIBRARY_PDF_MB` (50),
`MAX_UPLOAD_IMAGE_MB` (8) in settings; the question-paper form, the practice form
and the library upload now read them, so the message and the server-side check
cannot disagree. `deployment_check` fails a zero/negative ceiling.

---

## Additional checks

| Area | Result |
| --- | --- |
| Broken access control / IDOR | **PASS** — querysets are scoped at fetch time (`library/views.py:70,97,156`, `practice_views.py`, `views_candidate.py:468,653`); role mixins in `core/permissions.py:78-151` |
| Session management | **PASS** — `HttpOnly`, `SameSite=Lax`, `Secure` + HSTS in production; logout flushes the session |
| JWT | **N/A** — no JWT is issued; Google `id_token`s are verified with `google-auth` (audience, nonce, bounded clock skew) |
| CORS | **PASS** — no `django-cors-headers`, no wildcard header, same-origin only |
| Security headers | **PASS** — CSP (`security_headers.py`), `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` |
| HTTPS / cookies | **PASS →** `SECURE_SSL_REDIRECT` now switches on with `TRUST_PROXY_HTTPS=True`; `/healthz/` is exempt for the load balancer |
| Database permissions | **MANUAL** — the app user must own only its own database; see `docs/server-setup.md` |
| Deployment misconfiguration | `deployment_check` covers DEBUG, key, hosts, CSRF origin, public URL, cookies, HSTS, CSP, cache, throttles, hashing, admin, source maps, uploads |

---

## Files changed in this phase of the work

```
apps/core/throttle.py                     backoff, retry_after, penalise
apps/accounts/views.py                    429 + growing Retry-After (login/signup/reset/resend)
apps/questions/views.py                   upload 429 header + wait in message
apps/questions/practice_views.py          same
apps/questions/forms.py                   size from settings, no parser text leaked
apps/questions/practice_forms.py          size from settings
apps/library/founder_views.py             size from settings (max_pdf_bytes())
apps/core/views.py                        error_400/403/404/500
config/urls.py                            handler400/403/404/500
config/settings.py                        LOGGING, backoff + upload settings
templates/errors/{_shell,400,403,404,500}.html   new, database-free
apps/core/management/commands/deployment_check.py  backoff + upload rows
apps/core/test_security_hardening.py      backoff + upload + https-redirect tests
apps/core/test_error_pages.py             new (4 tests)
.env.example                              the new variables
```

## Verification

```
python manage.py check                       → no issues
python manage.py check --deploy (prod env)   → no issues, 0 warnings
python manage.py deployment_check            → 0 FAIL (dev profile fails by design)
pip-audit -r requirements.txt                → No known vulnerabilities found
python manage.py test apps.core              → green except the known pre-existing
                                               test_series_migration error on SQLite
python manage.py test apps.core.test_security_hardening   → 30 tests OK
python manage.py test apps.core.test_error_pages          → 4 tests OK
```

`apps.accounts` still shows its known SQLite concurrency/authoring-safety failures;
they fail identically before these changes and are unrelated to this work.

### Password hashing is fail-soft, not fail-open

`PASSWORD_HASHERS` is built by `apps/core/password_policy.py` from what is
actually importable. Without `argon2-cffi` the site hashes with PBKDF2-SHA256
(salted, ~600k iterations) and keeps verifying legacy hashes, so sign-up and
sign-in never break; a `core.W001` start-up warning and a blocking
`deployment_check` row make the fallback loud, so production cannot ship that
way unnoticed.

## Remaining risks

1. **Shared cache** — throttling is only exact with Redis/database cache and
   `TRUST_PROXY_HEADERS` set correctly behind the proxy. (MANUAL)
2. **CSP still allows `'unsafe-inline'` for scripts**, because inline handlers
   exist in templates. Removing it needs a nonce migration; tracked, not done.
3. **No malware scanning** on uploads (see 6.8).
4. **`django.db.backends` is silenced deliberately**; if you need SQL timing
   during an incident, raise it temporarily and remember parameters will print.
5. **Backups, HTTPS certificate, SMTP deliverability and database permissions**
   are infrastructure facts that no code review can prove. (MANUAL)

## Manual configuration before go-live

```text
DEBUG=False
SECRET_KEY=<64 random characters>
ALLOWED_HOSTS=<your host>
CSRF_TRUSTED_ORIGINS=https://<your host>
PUBLIC_BASE_URL=https://<your host>
TRUST_PROXY_HTTPS=True            # behind nginx/Caddy
TRUST_PROXY_HEADERS=True          # only if the proxy strips X-Forwarded-For
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST_USER=<gmail>
EMAIL_HOST_PASSWORD=<app password>
DB_ENGINE=postgres / DB_* …
CACHES -> Redis or database cache (multi-worker)
FOUNDER_TOTP_ENCRYPTION_KEY=<random, backed up>
# optional tuning: THROTTLE_*, MAX_UPLOAD_*, LOG_LEVEL
```

## Production-readiness verdict

The codebase is **ready for a controlled launch** once the manual list above is
configured: no Critical or High issue is open in the application code, the
dependency audit is clean, the go-live checker passes with production values, and
every security control that was added is covered by a test. The remaining items are
operational (cache, proxy headers, backups, certificate) plus three deliberate,
documented gaps: no malware scan, CSP still permits inline script, and throttling
accuracy depends on a shared cache.

---

# Part B — the 14-point attacker review

Assumption: the attacker controls the whole browser (can edit fields, URLs, JS,
cookies) and only the server's checks matter.

| # | Issue | Status | Severity | Evidence |
| --- | --- | --- | --- | --- |
| 1 | Admin routes without a server-side role check | **PASS** | — | `config/urls.py:15` mounts `/admin/` only when `ENABLE_DJANGO_ADMIN` (default off in production); Django then requires `is_staff`. Founder console: every view carries `FounderRequiredMixin` (`apps/core/founder_urls.py`), which needs `FounderAccess` + a fresh TOTP step-up. No admin JSON API exists. |
| 2 | IDOR on orders/profile | **PASS** | — | Objects are fetched already scoped: `library/views.py:70,97,156`, `practice_views.py:309,400,525,559`, `views_candidate.py:468,653` (404/403 on a foreign id). Checkout views filter by `user=request.user`. |
| 3 | Secrets in the client | **PASS** | — | Every secret is read from `os.environ` in `config/settings.py`; nothing is rendered into a template. The only payment value in HTML is the public Razorpay `key_id`. No build step, so no bundle can inline them. |
| 4 | Client-supplied price trusted | **PASS** | — | The server always charges `series.price_paise` from the database (`pack_views.py:138`); `expected_price_paise` is only compared for a mismatch (`:115`) and can never raise or lower the amount. |
| 5 | Quantity tampering | **PASS** | — | Quantity is not a request field: the order is created with `units=1` (`pack_views.py:138`). Amounts are `PositiveIntegerField` + `CheckConstraint`s (`payments/models.py:43`). |
| 6 | Fake payment / self-marked "paid" | **PASS** | — | Activation only after `verify_payment_signature` (`pack_gateway.py:106-113`) plus a provider API fetch, or a webhook whose HMAC is verified (`payments/views.py:168-180`). The browser cannot set a status field anywhere. |
| 7 | Coupon abuse | **N/A** | — | No coupon/promo/discount feature exists (`grep coupon|promo|discount` → none). Nothing to race. Long-term access is granted by `has_series_access`, never by a sandbox credit. |
| 8 | Mass assignment (role/is_staff/credits) | **PASS** | — | Registration forces `role` into `{STUDENT, TEACHER}` and pins `is_staff=False`, `is_superuser=False` (`accounts/forms.py:288-312`). Profile form lists 8 fields and none of them is `role`, `is_staff`, `is_superuser` or credits (`accounts/forms.py:365-375`). |
| 9 | OTP / login brute force | **PASS** | — | Login limited per identity and per IP with growing `Retry-After` (`accounts/views.py:106-131`, `core/throttle.py`). Code: 6 digits, 15-minute life (`verification.py:77`), 5 attempts then locked (`:109-115`), resend throttled. |
| 10 | Prompt injection | **N/A** | — | There is no conversational agent and no tool/function calling anywhere. The AI paths are single-shot transformations with fixed prompts (answer suggestion, OCR comparison) against a local model or an explicitly configured Gemini key; the model cannot call a function, read another user's data or change a record. |
| 11 | XSS | **PASS** | — | Autoescape is on everywhere; the single `\|safe` (`templates/founder/activity.html:7`) goes through `safe_audit_detail`, which returns a fixed string or a whitelisted pattern match (`templatetags/founder_display.py:78-87`). Every `innerHTML` write uses a constant or a class name (`static/js/*`, `exam_session.html:1015`). No `document.write`, no `eval`. |
| 12 | Upload type/size/content, storage, execution | **FAIL → fixed at the edge** | **Medium** | Type + size + magic bytes + real parse: `forms.py:130-160`, `practice_forms.py:44-62`, `founder_views.py:29`. Student-private files live outside the web root (`private_storage.py`) and are served with `no-store`. **Gap:** the original uploaded paper (`pdf_file`, `upload_to="question_papers/%Y/%m/"`) sat under the public media alias, so a guessed URL returned the founder's source PDF without a login. No template ever links it. **Fix:** nginx now returns 404 for `/media/question_papers/` and for dotfiles/backups/db/maps, with `nosniff` on media (`deploy/nginx/parikshara.conf:24-57`). Follow-up: move the field to `PrivatePracticeStorage` (needs a data migration). |
| 13 | Exposed files (.env, .git, backups, maps, debug) | **PASS → hardened** | Low | Only `/static/` and `/media/` are aliased; the repo root is never a docroot. Vendor `.map` files were deleted in the earlier audit. Added: dotfile and `*.bak/*.sqlite3/*.map/*.env/*.log` blanket 404s, `autoindex off`. `/healthz/` returns only `{"status": …}`. `DEBUG` must be `False` in production or `deployment_check` fails the deploy. |
| 14 | SQL/NoSQL injection, RLS | **PASS / N/A** | — | ORM only; the two raw calls are constant (`core/views.py:247` `SELECT 1`, `smoke_test.py:48`). No NoSQL store. Row-level security is N/A for a single-tenant install whose every query is already user-scoped at fetch time (see #2). |

## The three to ship first

1. **#12 — keep the source question papers off the public web.** Fixed at nginx
   today; the durable fix is moving `QuestionPaperUpload.pdf_file` onto
   `PrivatePracticeStorage` with a migration and an authorised view.
2. **#9 — shared cache for the throttles.** The limit only holds with Redis or the
   database cache; with several workers and `LocMemCache` each process counts
   separately. `deployment_check` warns, but it is an infrastructure step.
3. **#1 — keep `ENABLE_DJANGO_ADMIN=False` and `DEBUG=False`.** Both are enforced
   by the go-live check, and both are the difference between a hardened install
   and an open one.
