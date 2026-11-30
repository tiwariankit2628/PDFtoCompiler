# Pre-deployment security checklist

> Full 20-point audit with severity, file/line references and patches:
> [`docs/security-audit-deploy.md`](security-audit-deploy.md).

Every line below is either *implemented in code with a test* or *a manual step
for go-live*. Run the automated half with:

```powershell
.\venv\Scripts\python.exe manage.py deployment_check
.\venv\Scripts\python.exe manage.py test apps.core.test_security_hardening
```

The test module (`apps/core/test_security_hardening.py`, 16 tests) fails if a
control disappears: headers, JSON escaping, throttling, upload checks.

## 01 · Injection and input

| Control | Status | Where / how it is enforced |
| --- | --- | --- |
| SQL injection | Safe | Django ORM everywhere; no `.raw()`, `.extra()` or `RawSQL` in app code. The only `cursor.execute` is the health probe `SELECT 1` with no input (`apps/core/views.py`). |
| Cross-site scripting | Fixed | Autoescaping is on; the only `mark_safe` path escapes every fragment first (`apps/questions/templatetags/question_content.py`). Chart data used to be injected with `\|safe`; it now goes through `json_script`, which escapes `</script>` (`templates/exams/result_detail.html`, `teacher_exam_analytics.html`). CSP blocks third-party scripts. |
| CSRF | Safe | `CsrfViewMiddleware` on every route. One `csrf_exempt` exists: the Razorpay webhook, which verifies the HMAC signature over the raw body first, caps the body at 1 MB and de-duplicates by event id (`apps/payments/views.py`). `CSRF_TRUSTED_ORIGINS` must be https (checked by `deployment_check`). |
| File upload validation | Hardened | Question papers: `.pdf` extension, 25 MB cap and a real parse with PyMuPDF. Library chapters: 50 MB cap **and** a `%PDF-` magic-byte check before anything is written (`chapter_pdf_problem`). Images: format, pixel count, animated frames and size are checked with Pillow. Uploads land in private storage, served with `nosniff`, `Cache-Control: private, no-store`. |
| SSRF | Safe (nothing to attack) | No outbound request takes a URL from a user. Hosts are fixed: Razorpay API/webhook, Google's token endpoint (server-side code exchange), and the optional OCR providers whose endpoints come from settings, not request data. |

## 02 · Authentication and sessions

| Control | Status | Where |
| --- | --- | --- |
| Password strength | On | `AUTH_PASSWORD_VALIDATORS` (length, common, numeric, similarity). |
| Brute-force throttle | **New** | `apps/core/throttle.py` + limits in settings. Login counts per identity *and* per address, returns 429 with `Retry-After`, and clears on success. Registration (20/hour per address by default — a whole classroom can still sign up), verification resend and password reset are throttled too; every limit is a setting. |
| Session cookie | On | `HttpOnly`, `SameSite=Lax`, `Secure` when `DEBUG=False`. |
| Open redirect | Safe | Login `next` goes through `url_has_allowed_host_and_scheme`. |
| Google sign-in | Safe | Server-generated `state`, `nonce`, PKCE, one-time state consumption, `id_token` verified against Google keys with audience check. |
| Founder area | Safe | Separate `FounderAccess` row, TOTP step-up session, HTTPS required when not DEBUG, strict CSP and `no-store` on every founder response. |

## 03 · Authorization

Object access is scoped in the queryset (`filter(student=request.user)`,
`filter(track=user.exam_track)`, founder mixins), never by trusting an id from
the URL alone. Paid content is served only through views that check access; a
locked library page returns 404 rather than a blurred image.

## 04 · Transport and headers

| Header | Value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'self'`; scripts/styles from this origin (inline allowed for the existing templates) plus Razorpay's checkout; `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'` (follows `X_FRAME_OPTIONS`), `upgrade-insecure-requests` when not DEBUG. |
| `Permissions-Policy` | geolocation, microphone, camera, usb, midi, serial, hid all refused. |
| `X-Content-Type-Options` | `nosniff` |
| `Referrer-Policy` | `same-origin` |
| `Strict-Transport-Security` | 1 year, include subdomains, preload (when `DEBUG=False`) |
| `X-Frame-Options` | `DENY` |

Implemented in `apps/core/security_headers.py`; the founder area keeps its own
stricter policy. Switch off with `SECURITY_CSP_ENABLED=False` if a future
integration needs it, or append one directive with `SECURITY_CSP_EXTRA`.

## 05 · Data protection

* Paid question content and pages live outside `MEDIA_ROOT` (`PRIVATE_PRACTICE_ROOT`)
  and are streamed by access-checked views only.
* Private responses carry `Cache-Control: private, no-store`.
* Audit logs are shown through an allowlist formatter; free-text details are
  withheld (`safe_audit_detail`).
* Secrets stay in `.env`; `deployment_check` refuses the built-in development key.

## 06 · Abuse and availability

* Upload caps: 25 MB papers, 50 MB library PDFs, 8 MB answer-key images, pixel caps.
* Practice page caps and cloud-extraction page caps.
* Webhook body cap, event de-duplication, out-of-order refund handling.
* Login/registration/verification/reset throttles (see 02).
* The throttle counter uses the cache: run a shared cache (Redis or database)
  in production, otherwise each worker counts alone.

## 07 · Go-live manual steps

1. `DEBUG=False`, a fresh 64-character `SECRET_KEY`, real `ALLOWED_HOSTS`,
   `CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL` (all https).
2. `manage.py migrate`, `collectstatic --noinput`, then `deployment_check` with
   the production environment: zero FAIL lines.
3. HTTPS certificate installed; HTTP redirects to HTTPS
   (`SECURE_SSL_REDIRECT=True` or `TRUST_PROXY_HTTPS=True` behind a proxy that
   strips client-supplied `X-Forwarded-Proto`).
4. `FOUNDER_TOTP_ENCRYPTION_KEY` set, backed up, and different from any local key.
5. Database and `media/` backups scheduled and one restore tested.
6. One real verification mail to an outside inbox, one full attempt, one test
   payment (which still must not grant real access).
