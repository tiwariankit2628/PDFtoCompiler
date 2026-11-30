# Founder workspace: setup and security

The founder workspace is a **separate authorization**, not a synonym for the existing Super Administrator role. No account is enrolled automatically by the migration, `createsuperuser`, public registration, Google Sign-In, or the demo seed. The earlier Super Administration overview is replaced: an enrolled founder is directed to `/founder/`; another super-administrator keeps the ordinary operations dashboard and their existing permissions. This change does **not** remove or promote accounts.

The new workspace is read-only for business data. Its password + TOTP step-up, session state, sign-in events and audit records do write their own security/activity records. Account support deliberately shows metadata only: private PDF contents, question/answer text, scores, private filenames, class codes, passwords, OTPs and card data are not displayed or opened. A separate consent-based private-content support workflow has **not** been implemented.

## Before upgrading any real installation

1. Verify the target environment and branch. Back up the database **and** private files, verify the backup can be restored, and schedule maintenance. Do not replace an existing database, media folder, private files, `.env`, or user accounts with files from a clone or sandbox.
2. Install the updated `requirements.txt`, check `python manage.py migrate --plan`, apply `python manage.py migrate` to the correct database, run `python manage.py collectstatic --noinput` when using production static files, and restart the web and worker processes. The founder migration adds its own tables and a tracking-start marker; it does not backfill login events or change accounts, purchases, attempts, answers or timers. Rehearse with isolated synthetic data first, and test backup restoration only in a controlled recovery environment authorized to handle those private records.
3. The live public website and founder page should use the **same production application/database and protected storage**. Development/staging must use separate databases, private-file roots, configuration, accounts, secrets and provider credentials. Never enable `ALLOW_TEST_PAYMENT_CREDITS` against production data. A separate founder subdomain is optional future infrastructure, not required by this implementation.
4. In production use `DEBUG=False`, unique strong `SECRET_KEY`, secure session and CSRF cookies, valid HTTPS and correctly configured hostnames/origins. `/founder/` refuses insecure HTTP when `DEBUG=False`. Configure `TRUST_PROXY_HTTPS=True` only when your trusted reverse proxy strips client-supplied forwarding headers and supplies the actual scheme. Restrict access further with a VPN or proxy/network allowlist and use a WAF/rate limiting on the **normal login** too. The founder step-up rate limit does not rate-limit other login or administration endpoints. Have qualified personnel independently review the deployment and restore plan before exposing real data.
5. **Do not run `seed_admin` on a real installation.** Its published demo passwords are predictable, and the command now refuses to run with `DEBUG=False`. This does not remove or secure demo accounts that might already exist. Identify and secure or disable any such existing accounts without deleting protected records. Do not rely on the `DEBUG=False` guard if a deployment is misconfigured with debug enabled.

## Explicitly enroll the one intended founder

Only an existing active account with the stored `SUPER_ADMIN` role, a usable password and no pending email-verification requirement can be enrolled. An inconsistent student, teacher or ordinary admin row is ineligible even if its Django `is_superuser` flag is set. A `SUPER_ADMIN`-role account need not have that separate flag. Decide the exact account yourself; do not infer founder status from a name in a registrations list. Use a strong, unique account password; normal password login and the new authenticator factor are both required. Enrollment does not change the account's role, staff flag, superuser flag, or password.

1. Generate a **separate, random Fernet key** on the target server, for example:

   ```text
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Put the output in that environment's protected secret manager or private `.env` as `FOUNDER_TOTP_ENCRYPTION_KEY`. It must differ from `SECRET_KEY`, every `SECRET_KEY_FALLBACKS` value, and keys in other environments; reuse of a Django signing key is rejected. Restart the application so all web workers have the same key. Do not put it in Git, terminal recordings, tickets or chat. An empty, malformed or wrong key makes the founder area unavailable; there is no default key.
2. In a trusted server terminal, after checking the username and database, run:

   ```text
   python manage.py founder_access grant --username EXACT_EXISTING_USERNAME --confirm
   ```

   The command prints a complete **manual setup block once**: account name, issuer, the secret in
   readable groups of four, and the exact TOTP parameters. Treat that terminal output like a
   password: do not capture it in logs, screenshots or chat. The server stores the seed encrypted
   with the separate Fernet key, and the command refuses to overwrite an already enabled founder.

   **Easiest path: one command does everything.** It creates the encryption key if it is
   missing, enrolls the account, prints a scannable QR code in the terminal, saves the same code
   as `founder-2fa.png`, and offers to check a live code:

   ```text
   python tools/setup_founder.py
   ```

   Scan the QR with Google Authenticator / Authy / Microsoft Authenticator ("Scan QR code"),
   then sign in and open `/founder/`. Delete `founder-2fa.png` afterwards. If the account already
   has an authenticator, the script explains the revoke-then-grant pair instead of silently
   replacing it. The manual block below is still printed for apps without a camera.

   In the phone app choose **"Enter a setup key"** (not "Scan QR code") and copy these values
   exactly:

   | Field in the app | Value |
   | --- | --- |
   | Account name | the exact username, e.g. `localfounder` |
   | Issuer / key name | `PARIKSHARA` |
   | Secret / setup key | the printed 32 characters, spaces removed |
   | Key type | Time based (TOTP) |
   | Digits | 6 |
   | Period | 30 seconds |
   | Algorithm | SHA1 |

   The command also prints an `otpauth://` link for apps that accept a setup URI, and
   `--verify` asks for one live code so a mistyped secret is caught immediately. If the code is
   rejected, check the digits/period/algorithm, that the phone clock is automatic, and that the
   secret was copied without spaces. If the app added the account with the wrong parameters,
   delete it there, then revoke and grant again.
3. Sign in normally at `/auth/login/`, open `/founder/`, then enter the account password and a fresh authenticator code. The successful founder session lasts at most 15 minutes. Accepted TOTP time steps cannot be reused across browsers; wait for the next code when unlocking again. Five unsuccessful checks lock founder verification for 15 minutes across workers. The lock is not a global login lockout. The server clock must be synchronized; one adjacent 30-second TOTP step is allowed for clock drift.
4. Use **Lock** to close the founder session without changing the normal site login. Normal logout also closes it. These controls protect the founder pages only; they do **not** add 2FA to existing Django admin, the ordinary operations dashboard, or other services. Existing Django-superuser billing and role-management permissions remain as before and must be secured separately.

To revoke access immediately without changing the account:

```text
python manage.py founder_access revoke --username EXACT_EXISTING_USERNAME --confirm
```

Revocation does not require the encryption key and invalidates unlocked sessions on their next request; it cannot cancel a response that already passed authorization and is in progress. To replace a lost authenticator, revoke and then grant again in a trusted terminal. There are no recovery codes or self-service reset. If the encryption key is lost or replaced, existing seeds cannot be recovered without its protected backup; revoke and re-enroll **each** affected founder under the replacement key. Back up the key separately from the database, limit operator access, and test your recovery procedure. CLI grant/revoke events are attributed to “System”; use separately protected host/operator logs to identify the human operator.

## Page-wise study library

**Page library** in the founder workspace uploads one chapter PDF at a time and
turns every page into a private image with its own question. Students read the
page and answer in place; the first few pages of every chapter are free, and any
paid (or complimentary) series on the student's track unlocks the rest. Full
details, settings and the rights warning are in `docs/ncert-library.md`.

## Replacing the PDF on a card

A published test can still get a different paper while **no candidate has
attempted it**. Open the card's **Replace PDF**, upload the new file, review
every question and key, then publish again. The old test is taken off the
series and kept as a draft — questions, keys and any results already recorded
are never deleted.

What the studio refuses, and why:

- **A candidate (or the founder's own non-preview run) has attempted the test.**
  Scores would stop matching the paper; the new questions belong on another
  card.
- **The swap is on a paid card and students already paid for the series, but the
  confirmation box was not ticked.** Nothing else is required: the tick says you
  know real buyers exist, and no score, result or payment changes because nobody
  attempted this test. Existing series access is untouched.

An abandoned or failed payment window (a checkout that was never paid) is **not**
a purchase and never blocks a swap; only captured payments count as buyers.
Every replacement is written to the audit log with the number of paid students
who keep their access.

## Attaching a solutions PDF to a paper

Solutions are never mandatory at publish time and can be attached at any
moment. Every test card in the studio shows a **Solutions** column and an
**Add solutions** button that leads to the paper's solutions screen — before the
test is published, or long after it is live (the dashboard also warns when a
published card still has no solutions). The same link sits on the review,
preview and source pages.

Open that screen and upload the publisher's solutions/explanation file. The
upload itself changes nothing that students see.

- A solutions sheet prints one bordered card per question. That card is the cut:
  the stored picture is the card exactly as printed, with its border, colours and
  its "Trap Alert" band, and it can never reach into the neighbouring solution.
- Sheets printed without cards fall back to the heading-to-heading region in
  column order. A solution that continues on the next page gets one cut per page,
  stacked into a single picture.
- The machine-read text is kept only as a reference and an optional caption. The
  picture is what students see under "Step-by-Step Solution", so an imperfect
  transcription cannot reach a student on its own.
- A number printed twice (an answers summary followed by the worked solutions) is
  reported after the upload. A short answer listing is replaced by the longer
  worked solution; two real solutions to the same number are never merged — the
  first is kept and the collision is listed for review.
- Scanned files with no text layer are refused with a clear message: the cuts
  cannot be placed without the printed text.

Review each crop, then **Apply**. Applying writes to the staged questions only;
publishing copies the crop into the immutable test snapshot. For an already
published test, tick the "update live" option so the crops are attached to the
published snapshot as well.

## Giving a student a paid series for free

Two places, same action:

- **People → the student → Complimentary series access** — pick a series, how long
  it lasts and why.
- **The series page → Complimentary access** — type the student's username, email
  or account number.

What it does: that one account sees the series as unlocked and can start any
published test in it, exactly like a buyer. What it deliberately does **not** do:
create a checkout, a payment, a credit grant or any other money record. Nothing
here can appear as revenue, and refund logic is not involved. This is the reason
a complimentary grant is not implemented as a fake "paid" checkout.

Rules the panel enforces:

- Founder step-up is required, exactly like every other founder write; a student
  or teacher cannot call the route at all.
- Only a student account can receive it, and only one live grant per student per
  series exists. Granting again says it is already open instead of duplicating.
- Duration is 90 days, 6 months, 1 year or no expiry. Access simply stops at the
  end date; nothing is deleted.
- Every grant and every revocation is written to the audit log with the account,
  the series, the reason and the end date — never a name, email or payment detail.
- **Revoke** removes access only. Attempts already started, submitted results and
  review pages stay exactly as recorded, because results are the student's record.

The student sees "Series unlocked" with one honest line: *access was provided by
PARIKSHARA support, no payment was taken*. Revenue, payer counts and payment
ledgers are untouched by design.

## Confirming a student's email when mail does not reach them

A student who cannot receive the verification email cannot start a test. Open
**People**, search the account, and open it: the *Profile & access* card offers
**Mark this email verified**. The action is recorded in the audit log, needs the
founder step-up like every other write, and disappears once the address is
verified. It does not change the role, the track, credits, or any attempt.

Use it only after the student confirms the address is theirs. The ordinary route
is the six-digit code in the verification email (or "Continue with Google" for a
Gmail address); see [email-setup.md](email-setup.md). Without founder access,
Django admin → Users → tick `is_verified` provides the same recovery.

## What the numbers mean

- **Registered students/teachers** are accounts in those current roles. “Enabled” means `is_active`; it does not mean online. JEE/NEET counts use the explicit current student track. Unclassified legacy accounts are not guessed.
- **Recorded sign-ins** come from successful Django sign-in events after the migration's start marker, including automatic sign-in after registration. They are unique people separately from total sign-in events. If an account is deleted, its anonymized event remains in the event count but cannot be included among identifiable unique people. The daily table marks earlier untracked days as unavailable rather than zero and marks the first tracking day as partial. The previous `last_login` value remains visible as a single timestamp, not a reconstructed history. Logging failures are reported to server logs and do not block ordinary sign-ins; interruptions can create gaps. These counts are not unique website visitors or people currently online. Dates are displayed in the configured Asia/Kolkata timezone.
- **Attempts** include private practice, classroom, series and other/institutional types as separate categories. The “in progress” database status can include an overdue attempt until its existing expiry processing runs; it is not an online count. Account support displays the original recorded expiry without changing it.
- **Payments** combine recorded pack and legacy plan payments. Distinct payers are deduplicated across both systems, including people whose captured payment was later refunded. Counts exclude failed payments from captures; INR sums exclude other currencies, and non-INR table amounts are shown in recorded minor units without assuming their decimal scale. Refund totals only sum refund rows actually recorded. Provider-reported refund status can precede those rows, so no net revenue is invented. Payment tables have no per-record mode field; the currently implemented gateways are test-only, and imported or altered data needs independent verification. No real-money revenue or live activation is claimed. Verify reconciliation, KYC, production implementation and actual provider behavior before any approved live launch.
- **Series** report assigned slots and the existing readiness checks for content, track, private assets and confirmed keys. A missing slot is not an invented test. The first of 16 is free, then ₹299 for the other 15. New PDF packs are ₹299/20 after the first free PDF; student classroom packs ₹99/20 after the first free classroom start; teacher packs ₹299/20 after the first free 24-hour activation. New pack credits do not expire; historical plans may have different terms. Forty students is not a cap.
- **Alerts** are database flags needing review, not confirmed incidents. Exam browser signals are not proof of cheating. Audit and sign-in history contain only events actually recorded; audit records are not tamper-proof. Historical audit descriptions can contain filenames, titles or scores, so the founder workspace shows their event metadata while withholding their free text; only strictly matched, safe founder-action details are displayed. Original logs are not changed. Use independently protected, centralized append-only security logs, monitoring, retention, access review and alerts in a real deployment. Do not record founder form bodies, authenticator secrets or raw private search terms in reverse-proxy logs.

The founder security controls are application-level defenses, not a guarantee of safety against a compromised operator, server, database, encryption key, browser, existing privileged role or vulnerable dependency. Review all remaining privileged endpoints, backups, infrastructure and incident-response procedures before production.
