# Pre-production security audit — 20-point checklist

**Scope:** whole repository (`apps/`, `config/`, `templates/`, `static/js`), branch
`arena/f58fd237-pdftocompiler`.
**Method:** manual review of every route, form, upload path, template and
settings block, plus `manage.py deployment_check`, `manage.py check --deploy`,
`pip-audit -r requirements.txt`, and the regression suite
`apps/core/test_security_hardening.py` (22 tests).

Severity: **Critical** = full account/system compromise, **High** = data exposure
or privilege escalation, **Medium** = limited impact / needs a precondition.

Colour key for status: **FIXED** (code changed in this audit), **PASS** (already
correct, reference given), **N/A** (control does not apply to this architecture).

---

## 01 · Injection & input

### 1.1 SQL injection — PASS
* `apps/core/views.py:248` — the only raw SQL in the project is `cursor.execute("SELECT 1")` in the health probe: no interpolation, no user input.
* No `.raw()`, `.extra()`, `RawSQL` or f-string SQL anywhere in `apps/`.
* Everything else goes through the ORM, including the search filters (`icontains`, `Q()`).

### 1.2 Cross-site scripting — **FIXED (High)**
* **Vulnerability (was):** chart data was injected into a `<script>` block as raw JSON — `templates/exams/result_detail.html` lines 404/428-430 and `templates/exams/teacher_exam_analytics.html` lines 202-203/231 used `{{ …_json|safe }}`. A subject, section or difficulty label containing `</script><script>…` would execute in every student's browser that opened the result page.
* **Patch:** the views now pass Python objects (`apps/exams/views_analytics.py:174-190, 530-548`) and the templates embed them with Django's `json_script` (`templates/exams/result_detail.html:400-404`, `templates/exams/teacher_exam_analytics.html:199-201`), which escapes `<`, `>` and `&`; the JS reads `JSON.parse(document.getElementById(…).textContent)`.
* **Also:** CSP now restricts scripts to this origin plus Razorpay (`apps/core/security_headers.py`), so an injected inline handler from a third-party domain cannot load.
* **Other `mark_safe` sites are safe:** `apps/questions/templatetags/question_content.py:47,54` escape every fragment before marking it safe; `safe_audit_detail` (`apps/core/templatetags/founder_display.py:78`) only returns allowlisted text.
* **Guard:** `test_a_hostile_subject_is_escaped_in_the_result_page` renders a real result page with `</script><script>alert('xss')</script>` as the subject and asserts the page contains `\u003C/script\u003E` and not executable markup.

### 1.3 CSRF — PASS
* `django.middleware.csrf.CsrfViewMiddleware` is active (`config/settings.py:95`); every state-changing view is CSRF-protected.
* Single `@csrf_exempt` — the Razorpay webhook (`apps/payments/views.py:168`) — is protected by HMAC verification (`:179`), a 1 MB body cap and event de-duplication; it never reads a session.
* `CSRF_TRUSTED_ORIGINS` must be https (enforced by `deployment_check`).

### 1.4 File upload validation — **FIXED (High)**
* **Vulnerability (was):** the library chapter upload (`apps/library/founder_views.py`) validated only the extension and size; a renamed HTML/ZIP file named `chapter.pdf` reached disk before anything parsed it.
* **Patch:** `chapter_pdf_problem()` (`apps/library/founder_views.py:29`) now checks the `%PDF-` magic bytes in addition to extension and the 50 MB cap, and the view refuses before saving.
* Already strong: papers require `.pdf`, 25 MB and a real PyMuPDF parse (`apps/questions/forms.py:123-147`); student practice adds a page cap (`apps/questions/practice_forms.py:44-62`); images are decoded with Pillow and rejected on format/size/pixel/animation (`apps/questions/answer_key_image.py:70-95`).
* Uploads land in private storage and are served with `nosniff` + `Cache-Control: private, no-store` (`apps/questions/practice_views.py:110-120`).

### 1.5 SSRF — PASS (no user-controlled URL)
* Every outbound request targets a fixed host: Razorpay SDK, Google's token endpoint (`apps/accounts/google_signin.py:239`), optional OCR providers whose base URL comes from settings, never from a request.
* No "fetch this URL" feature exists, so there is nothing to point at `169.254.169.254`.

---

## 02 · Auth & access control

### 2.1 BOLA / IDOR — PASS
* Every object fetch is scoped in the queryset, not checked after loading:
  * `apps/library/views.py:70` (`track=request.user.exam_track`), `:97-99`, `:156` (image endpoint re-checks access; locked pages 404).
  * `apps/questions/practice_views.py:309,400,447,460,525,559,567` (`uploaded_by=request.user`, `creator=request.user`).
  * `apps/exams/views_candidate.py:468,653` — attempt sessions compare `attempt.student != request.user` and raise 403.
* Paid content is only served through access-checked views; nothing is reachable by guessing an id across tracks.

### 2.2 Rate limiting — **FIXED (High)**
* **Vulnerability (was):** only the verification code had a counter. Login, sign-up, resend and password reset were unlimited — unlimited password guessing and unlimited verification mail.
* **Patch:** `apps/core/throttle.py` (cache-backed, hashed keys) plus:
  * login — per identity and per IP, 429 + `Retry-After`, cleared on success (`apps/accounts/views.py:106-131`);
  * registration, 20/hour per address (`:45-60`);
  * verification resend (`:218-227`);
  * password reset (`:317-330`);
  * PDF uploads — the most expensive request — 12/hour per account (`apps/questions/practice_views.py:180-188`, `apps/questions/views.py:236-244`).
* Limits are settings (`THROTTLE_*`), so they can be tuned without a deploy.

### 2.3 Password hashing — **FIXED (Medium)**
* **Vulnerability (was):** Django's default PBKDF2-SHA256 only; the checklist requires Argon2/Bcrypt.
* **Patch:** `PASSWORD_HASHERS` now starts with `Argon2PasswordHasher` (`config/settings.py:160`), Argon2id with Django's recommended cost (100 MB, 2 passes, 8 lanes). PBKDF2 stays listed so existing hashes still verify and are re-hashed on next login.
* `argon2-cffi>=23.1` added to `requirements.txt`.
* Guard: `test_new_passwords_use_argon2id`, `test_an_old_pbkdf2_hash_still_verifies`.

### 2.4 MFA — **FIXED (Medium)** (was: partial)
* **Vulnerability (was):** the founder console has TOTP step-up (`apps/core/founder_security.py:101-154`), but Django's own `/admin/` had password-only access — the highest-value login had no second factor.
* **Patch:** Django admin is no longer mounted in production unless explicitly enabled (`config/settings.py:391-396`, `config/urls.py:17`); its path is configurable (`DJANGO_ADMIN_PATH`). The founder console keeps `FounderAccess` + encrypted TOTP + HTTPS requirement + `no-store` headers.
* `deployment_check` warns while admin is enabled.

### 2.5 Server-side permissions (RBAC) — PASS
* Role mixins live in `apps/core/permissions.py`: `SuperAdminRequiredMixin:99`, `AdminRequiredMixin:115`, `TeacherRequiredMixin:131`, `StudentRequiredMixin:151`, all layered on `ActiveUserRequiredMixin:78`.
* Founder routes additionally require `FounderAccess` + a fresh step-up, and writes call `lock_founder_for_write()`.
* Templates hide buttons as a courtesy only; every action re-checks on the server (verified by the 429/403 tests and the existing role suites).

### 2.6 Database row-level security — N/A (documented)
* This deployment is single-tenant: one database per installation, no Supabase/PostgREST, and every query is filtered by user/track in the ORM (2.1).
* If the data is ever moved to Supabase, RLS must be enabled **and tested** per table before pointing the app at it; that is recorded as a go-live condition in `docs/security-checklist.md`.

---

## 03 · Secrets & tokens

### 3.1 JWT secret strength — N/A
* The app issues no JWTs. Google ID tokens are *verified*, not minted: `apps/accounts/google_signin.py:162` fetches Google's keys with a bounded clock skew and checks audience and nonce (`:183`). There is no JWT secret to strengthen.

### 3.2 Server-side API keys only — PASS
* No key appears in a template or JS file (`grep` for `sk_live|rzp_live|MATHPIX|GEMINI_API_KEY` across `templates/` and `static/js/` returns nothing).
* Razorpay's *public* key id is the only value sent to the browser (`templates/payments/checkout.html:6`); the secret stays in the server SDK.
* `deployment_check` refuses the built-in development `SECRET_KEY`.

### 3.3 No auth tokens in browser storage — PASS
* `grep` for `localStorage|sessionStorage` across `static/js/` and `templates/` returns **zero** hits.
* Sessions and the CSRF token live in cookies: `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` on with `DEBUG=False` (`config/settings.py:402-403`), `HttpOnly` and `SameSite=Lax` by default (asserted by `deployment_check` and `SecurityHeaderTests`).

### 3.4 No default credentials — **FIXED (High)**
* **Vulnerability (was):** `apps/accounts/management/commands/seed_admin.py` created `admin/admin12345`, `teacher/teacher12345`, `student/student12345`. It refused `DEBUG=False`, but one mistaken `DEBUG=True` on a public host would have published an admin login.
* **Patch:** the command now generates a random 16-character password per account, prints it once, rejects an explicit password shorter than 12 characters, and still refuses to run with `DEBUG=False`.
* Guard: `SeedCommandTests` (refuses without DEBUG, passwords are random and work, `admin12345` never appears).

---

## 04 · Config & hygiene

### 4.1 Strict CORS — PASS
* `django-cors-headers` is not installed and no `Access-Control-Allow-*` header is ever set, so cross-origin reads are impossible by default; there is no wildcard to tighten.
* Razorpay's JS is allowed by CSP explicitly (`script-src … https://checkout.razorpay.com`), not by CORS.

### 4.2 Webhook signature verification — PASS
* `apps/payments/views.py:168-180`: raw body read once, `verify_webhook_signature(body, signature, RAZORPAY_WEBHOOK_SECRET)` before JSON parsing, 413 above 1 MB, event-id de-duplication, out-of-order refund handling that never re-activates access.

### 4.3 Source maps disabled — **FIXED (Medium)**
* **Vulnerability (was):** three vendor `.map` files (`bootstrap.min.css.map`, `bootstrap.bundle.min.js.map`, `chart.umd.js.map`) were committed and would be published by `collectstatic`.
* **Patch:** the maps are deleted and the `sourceMappingURL` comments stripped from the minified files, so browsers never request them and `collectstatic` does not fail. `deployment_check` warns if any `*.map` reappears in `STATIC_ROOT`; the deployment doc now uses `collectstatic --ignore "*.map"`.
* Guard: `apps/core/test_static_assets.py` asserts the maps are not resolvable.

### 4.4 No PII/secrets in logs — **FIXED (Low)**
* Application logs contain no credentials, tokens or bodies: `logger.warning/error` calls are generic (`apps/accounts/verification.py:197,215`, `:google_signin.py:209,253`, `apps/core/signals.py:25`).
* Sentry, when enabled, runs with `send_default_pii=False` (`config/settings.py:460`).
* **Patch:** audit rows no longer trust a spoofable `X-Forwarded-For`; `log_audit` uses the same trusted-proxy rule as the throttle (`apps/core/utils.py`), so recorded addresses are real.
* The founder audit table keeps actor + IP on purpose (security record) and shows descriptions through an allowlist formatter.

### 4.5 Dependency patching — **FIXED (High)**
* **Vulnerability (was):** `pip-audit -r requirements.txt` reported 7 advisories against `cryptography 46.0.7` (PYSEC-2026-3552/3553/3554, GHSA-537c-gmf6-5ccf).
* **Patch:** `requirements.txt` now pins `cryptography>=50,<51`; the suite was run against 50.0.2 (founder encryption, library, Google sign-in) and passes.
* Re-scan is clean: **"No known vulnerabilities found"**. Run `pip-audit -r requirements.txt` before every deploy.

---

## Verification commands

```powershell
.\venv\Scripts\python.exe manage.py deployment_check          # 0 FAIL required
.\venv\Scripts\python.exe manage.py check --deploy            # Django's own list
# both of the above judge whatever .env is active; to judge the production file:
.\venv\Scripts\python.exe manage.py deployment_check --env-file .env.production
.\venv\Scripts\python.exe tools\check_production_env.py --django-check
.\venv\Scripts\python.exe manage.py test apps.core.test_security_hardening
.\venv\Scripts\pip-audit.exe -r requirements.txt              # pip install pip-audit
```

### If `deployment_check` fails on your laptop

That is the report doing its job, not a crash. It reads the `.env` in front of
it; on a development checkout that file says `DEBUG=True`, so DEBUG, the secret
key, `CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL`, the two cookie lines and (when
SMTP is unset) the mail lines fail. Each FAIL now names the variable to set —
the healthy wording is only printed on the OK line. To judge the real site,
run the same command with the production environment loaded:

One command, no helper needed (re-runs the check with that file, prints no values):

```powershell
.\venv\Scripts\python.exe manage.py deployment_check --env-file .env.production
```

If `.env.production` does not exist yet, the helper creates and fills it:

```powershell
.\venv\Scripts\python.exe tools\check_production_env.py --init   # once
.\venv\Scripts\python.exe tools\check_production_env.py --fill   # domain + Gmail + app password
.\venv\Scripts\python.exe tools\check_production_env.py
```

By hand instead:

```powershell
# only for this PowerShell window; nothing is written
Get-Content .env.production | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        Set-Item -Path "env:$($matches[1])" -Value $matches[2].Trim().Trim('"')
    }
}
.\venv\Scripts\python.exe manage.py deployment_check
```

Target: `No blocking item found.` — WARNs are judgement calls, FAILs are
blockers. (Full walkthrough: `docs/deployment.md`, Step 4.)

## Remaining manual items (cannot be proven from code)

1. HTTPS certificate + `SECURE_SSL_REDIRECT` or a trusted proxy header.
2. `SECRET_KEY` and `FOUNDER_TOTP_ENCRYPTION_KEY` fresh, unique, backed up.
3. Database + `media/` backups scheduled, one restore tested.
4. One real verification mail to an outside inbox, one full attempt, one test payment.
5. If Supabase/Postgres RLS is introduced later, enable and test policies per table.
