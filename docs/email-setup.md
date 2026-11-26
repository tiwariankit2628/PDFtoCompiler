# Email that actually reaches students

A new student cannot start work until the address is verified, and that link
travels by email. This page explains how to make the mail leave the server,
what it costs, and what to do when a message does not arrive.

## What it costs: nothing

Gmail's SMTP relay with an **app password** is free. There is no paid tier, no
credit card and no third-party account to create. Limits on a free Gmail
account are about **500 recipients per day**, which is far more than a new test
series needs. If the platform later outgrows that, the same settings can point
at any SMTP provider without a code change.

Free alternatives if Gmail ever stops suiting you:

| Route | Cost | Notes |
| --- | --- | --- |
| Gmail SMTP + app password | Free | ~500 recipients/day, simplest setup |
| Google Workspace mailbox | Paid per user | 2,000 recipients/day, uses your own domain |
| Brevo / Resend / Postmark free tiers | Free tier | Better bulk reputation, needs a verified domain for best delivery |
| Google Sign-In (already built in) | Free | Students with a Gmail address can verify by connecting Google; no mail is sent |

Google Sign-In is not a mail service: it only confirms addresses hosted at
Google. Password registrations on other domains still need the email link.

## Who receives it

Yes — the link goes to **any valid address** the student registers with:
`@gmail.com`, `@yahoo.com`, `@outlook.com`, a school or college domain,
anything. The app never asks the operator for a recipient; it mails the address
on the account, one message per registration or resend.

Two practical limits come from Gmail itself, not from this project:

| Limit | Free Gmail | Notes |
| --- | --- | --- |
| Recipients per rolling 24h | about **500** | Counts addresses, not messages |
| Recipients per message through SMTP | about **100** | This app always sends to one address |
| What may be sent | transactional mail such as verification | No marketing, newsletters or cold lists |

When the ceiling is crossed, Gmail blocks outbound mail for up to 24 hours —
registration would then fail silently for everyone. To keep that from becoming
an outage, set a local budget slightly below the provider limit:

```text
EMAIL_DAILY_LIMIT=450
```

Once the budget is used, the verification page says the limit is reached instead
of promising a mail that will never leave; `python manage.py email_status` shows
the budget in force. The count resets daily and is kept in the cache.

Reputation rules that matter for a small project:

- Send only transactional verification mail from this address. Gmail's terms
  forbid using it for bulk or marketing mail, and one report can cost the quota.
- Typo'd addresses bounce. A few bounces are normal; a burst is not.
- Institutional domains filter aggressively. A student who finds the message in
  Spam should mark it "Not spam" once; that is the single most useful action.
- Everything above stops being a concern when the project has its own domain
  with SPF, DKIM and DMARC, or uses a transactional provider.

## One-time setup (about five minutes)

1. Open the Google account that will send the mail.
   Security → **2-Step Verification** → turn it on.
2. Still in Security → **App passwords** (available only after step 1) →
   create one named `PARIKSHARA`. Google shows a 16-character password
   **once**; copy it. A normal Gmail password will not work.
3. In the project root run the helper and paste that password when asked; the
   typing is hidden and nothing is echoed back:

   ```powershell
   .\venv\Scripts\python.exe tools\configure_email.py
   ```

   It asks for the sending Gmail address (default
   `pariksharasupport@gmail.com`) and the public address students open
   (`http://127.0.0.1:8000` while testing locally; the real `https://` origin
   once deployed). It backs up `.env`, then rewrites only the mail keys.

4. Restart the server, then check the wiring without sending anything:

   ```powershell
   .\venv\Scripts\python.exe manage.py email_status
   ```

5. Send one real message to an inbox you control, and confirm it arrives:

   ```powershell
   .\venv\Scripts\python.exe manage.py check_smtp_delivery you@gmail.com --confirm-send
   ```

6. Register a throwaway student account on the site and open the link from the
   inbox. That is the full loop a real student will take.

## Rules the app already enforces

- `PUBLIC_BASE_URL` builds the link. It is never taken from the request Host
  header, so a spoofed header cannot redirect verification.
- Links expire after **24 hours**, are single use, and a resend invalidates the
  previous link. Resends are throttled to one per minute per account.
- Clicking the link only shows a confirmation page; the account changes on the
  CSRF-protected POST, so link scanners and antivirus previews cannot verify an
  account by accident.
- Unverified accounts cannot start new tests, upload PDFs, activate classrooms,
  check out a pack, or publish a test. A test already in progress keeps its
  original timer.

## Password reset mail

"Forgot password?" uses the same SMTP settings and the same daily budget as
verification, with four differences worth knowing:

- The link is built from `PUBLIC_BASE_URL`, never from the request `Host`
  header, so a spoofed header cannot redirect a reset to another site.
- It is single use and expires in 24 hours (`PASSWORD_RESET_TIMEOUT`).
- The same address can request one link per minute and five per day; the page
  says so instead of quietly resending.
- The page never reveals whether that address has an account. "If an account
  with that address exists…" is intentional, and it is the correct behaviour for
  a public site.

Both flows stop when `EMAIL_DAILY_LIMIT` is used up, so one cannot starve the
other. If a student says no reset mail arrived, first run `email_status`, then
check whether the address matches the account exactly.

## When a message does not arrive

| Symptom | Cause | Fix |
| --- | --- | --- |
| Nothing at all, page says the email was not configured | `PUBLIC_BASE_URL` empty, or `.env` was edited without a restart | Fill it in with the helper, restart, re-check `email_status` |
| The terminal prints the message instead of sending | console backend is still selected | Choose the SMTP backend (the helper does this) |
| `535 Username and Password not accepted` | a normal password, or 2-Step Verification is off | Create an app password and paste it into the helper |
| `530` / "less secure app" error | the old "less secure apps" switch was removed by Google | Use an app password instead |
| Students find the mail in Spam | new sender reputation | Ask them to mark "Not spam"; a custom domain with SPF/DKIM fixes it permanently |
| Works locally, silent after deploy | the deployed environment still has the old variables | Set the same keys on the host, then restart the service |

## If a student is stuck right now

Open Django admin → Users → the account → tick **is_verified** and save. The
student can sign in immediately. Changing the address later resets verification,
which is intentional. The verification page also offers "connect Google" as a
second, mail-free route for Gmail addresses.

Never commit real credentials. `.env` is ignored by Git; on a deployed host keep
the same values in the service's environment or secret manager.
