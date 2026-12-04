# Taking PARIKSHARA live

> Running your own Linux box (₹450-800/month, free DuckDNS subdomain, one-command
> releases and rollback)? Use [server-setup.md](server-setup.md) instead of this
> page, then keep [release-process.md](release-process.md) open for updates.

This is the shortest honest path from "runs on my laptop" to "a student can open
a link on their phone". Check each step; the last one is machine-checked.

## What you need

| Item | Cost | Notes |
| --- | --- | --- |
| A server that runs Python | Free tier or ₹0–₹500/month | Render, Railway, Fly.io, or a ₹350/month VPS |
| PostgreSQL database | Free tier available | Neon, Supabase, Render Postgres, or the VPS itself |
| Domain (optional but recommended) | ₹700–₹1,200/year | The free `*.onrender.com` style address works for testing |
| HTTPS certificate | Free | Let's Encrypt, or automatic on Render/Railway/Fly |
| Gmail SMTP for verification mail | Free | See [email-setup.md](email-setup.md) |

You do **not** need Razorpay live keys to launch: payments can stay in test mode
while students use the free series slot. Do not enable real money until the
checklist at the end passes.

## Step 1 — Produce a production `.env`

Copy `.env.example` on the server and change at least:

```text
DEBUG=False
SECRET_KEY=<64+ random characters, unique to this server>
ALLOWED_HOSTS=parikshara.example
CSRF_TRUSTED_ORIGINS=https://parikshara.example
PUBLIC_BASE_URL=https://parikshara.example
X_FRAME_OPTIONS=DENY
TRUST_PROXY_HTTPS=True          # only behind a proxy that sets X-Forwarded-Proto
DB_ENGINE=postgres
DB_NAME=parikshara
DB_USER=parikshara
DB_PASSWORD=<database password>
DB_HOST=<database host>
DB_PORT=5432
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST_USER=pariksharasupport@gmail.com
EMAIL_HOST_PASSWORD=<Google app password>
DEFAULT_FROM_EMAIL="PARIKSHARA <pariksharasupport@gmail.com>"
EMAIL_DAILY_LIMIT=450
FOUNDER_TOTP_ENCRYPTION_KEY=<long random value, backed up separately>
```

Generate the secret with Python, not by hand:

```powershell
.\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(64))"
```

Never commit this file. Keep a copy in a password manager: losing
`SECRET_KEY` signs everyone out, and losing `FOUNDER_TOTP_ENCRYPTION_KEY`
locks the founder area.

## Step 2 — Database and files

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py collectstatic --noinput --ignore "*.map"
.\venv\Scripts\python.exe manage.py createsuperuser
```

### After every code update (existing install)

**First, install the dependencies** — a pull can add a package:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Skipping this shows up as a crash page rather than a missing package, for
example `Couldn't load 'Argon2PasswordHasher' algorithm library: No module
named 'argon2'` on the sign-up page. The site now survives that case on
PBKDF2 with a `core.W001` warning at start-up and a blocking
`deployment_check` line, but the fix is still one command.


`runserver` prints, in red, "*You have N unapplied migration(s) ... for app(s): x*"
whenever new code ships a migration. Nothing is broken: the database is simply
older than the code. Stop the server, back up, migrate, restart:

```powershell
Copy-Item db.sqlite3 "db-$(Get-Date -Format yyyyMMdd-HHmm).bak"
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py migrate --check
```

`migrate --check` prints nothing and exits 0 when the database is up to date.
Until you migrate, the new screens fail with "no such table" — for example the
page-wise library (`library`) or the paid-series access table (`payments`).

`media/` (uploaded PDFs and extracted images) must be on a **persistent disk**.
Most free tiers wipe the filesystem on redeploy, which silently deletes every
uploaded paper. Mount a volume, or use object storage, before inviting students.

## Step 3 — Serve it

WhiteNoise already serves static files. Run the app with a real server, not
`runserver`:

```bash
gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 120
```

`--timeout 120` matters: a large PDF extraction is a long request. On a free
tier with a 30-second request cap, large uploads will time out; test with the
papers you actually plan to publish.

Behind nginx/Caddy, forward `X-Forwarded-Proto` and keep `TRUST_PROXY_HTTPS=True`.
With Caddy, HTTPS is automatic; with nginx use certbot.

`TRUST_PROXY_HTTPS=True` also switches on Django's own `SECURE_SSL_REDIRECT`, so a
misconfigured proxy cannot quietly serve the site over plain http. Only
`/healthz/` stays reachable over http, for the load balancer. Set
`SECURE_SSL_REDIRECT=False` explicitly if something in front already redirects
and Django must still answer plain http itself.

## Step 4 — Verify before telling students

```powershell
.\venv\Scripts\python.exe manage.py deployment_check
```

It prints OK / WARN / FAIL for DEBUG, the secret key, hosts, CSRF origin, the
verification origin, SMTP, cookies, HSTS, database engine and static files, and
exits non-zero while anything blocking remains. It never prints a secret. Every
FAIL line names the exact variable to change, so the report *is* the checklist.

### Reading the report on a development machine

On a local checkout the command is expected to fail: it reads your `.env`,
which has `DEBUG=True`. The report starts with

```text
Development profile detected (DEBUG=True).
```

and then fails on `DEBUG`, `SECRET_KEY`, `CSRF_TRUSTED_ORIGINS`,
`PUBLIC_BASE_URL`, the SMTP lines and the two cookie lines. Nothing is broken
and no data is touched — those lines only turn OK with production values.

To see the real verdict **without touching your working `.env`**, point the same
command at the production file — it re-runs itself with those values and prints
nothing secret:

```powershell
.\venv\Scripts\python.exe manage.py deployment_check --env-file .env.production
```

If the file does not exist yet, the helper creates and fills it (it prints no
values):

```powershell
.\venv\Scripts\python.exe tools\check_production_env.py --init   # once
.\venv\Scripts\python.exe tools\check_production_env.py --fill   # answers 3 questions
.\venv\Scripts\python.exe tools\check_production_env.py
```

`--fill` asks for the domain, the Gmail address and the App password (typed
without echo). No domain yet? Type any host (`parikshara.example`) to rehearse
the report and re-run `--fill` when the real one exists -- nothing breaks, and
`docs/server-setup.md` shows a free `yourname.duckdns.org` with real HTTPS.
It writes and writes `DEBUG=False`, `ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL`, `TRUST_PROXY_HTTPS` and the four
SMTP lines. Re-run it whenever the domain changes; it replaces lines in place
instead of adding duplicates.

The long form, if you prefer to do it by hand, is to load the production file
into one PowerShell session and run the same command:

```powershell
Get-Content .env.production | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        Set-Item -Path "env:$($matches[1])" -Value $matches[2].Trim().Trim('"')
    }
}
.\venv\Scripts\python.exe manage.py deployment_check
```

Close the window afterwards (the variables live only in that session). The goal
is the last line `No blocking item found.` with only WARNs left; WARNs are
judgement calls (SQLite, one worker, no HSTS over plain HTTP), FAILs are not.

Then, by hand, in this order:

1. `manage.py email_status` → "No configuration problem found".
2. `manage.py check_smtp_delivery <your own outside address> --confirm-send`.
3. Register a throwaway student **on the live site** and open the link from the
   received mail, on a phone if possible.
4. Start the free test, answer one question, submit, and read the review.
5. Restart the service and confirm the account and the attempt still exist.
6. Take a database backup (`pg_dump`) and restore it once into a scratch
   database — an untested backup is not a backup.

## Step 5 — After launch

- **Backups:** nightly `pg_dump` plus the `media/` directory, kept off the server.
- **Monitoring:** at minimum an uptime check on `/` and an email to yourself if
  it fails. Check the Gmail quota: a blocked sender looks exactly like a broken
  signup.
- **Logs:** `django.request` warnings are where a failed extraction or a 500
  surfaces first.
- **Payments:** remain in test mode until a real Razorpay account, webhook and
  refund path are verified end to end. `ALLOW_TEST_PAYMENT_CREDITS` must stay
  `False` on production data.
- **Content:** every published test needs a reviewed answer key. Extraction can
  misread formulas and tables; the review step is the safety net.

## Common launch failures

| Symptom | Cause | Fix |
| --- | --- | --- |
| `DisallowedHost` | domain missing from `ALLOWED_HOSTS` | add it, restart |
| `CSRF verification failed` on login | origin missing from `CSRF_TRUSTED_ORIGINS`, or wrong scheme behind a proxy | add `https://domain`, set `TRUST_PROXY_HTTPS=True` |
| Verification link points at `127.0.0.1` | `PUBLIC_BASE_URL` still local | set the real https origin, restart |
| Static files 404, page unstyled | `collectstatic` not run, or `DEBUG=False` without WhiteNoise | run it, redeploy |
| "This site's public address is not configured yet" after sign-up | `PUBLIC_BASE_URL` is empty or malformed, so no verification link can be built | set `PUBLIC_BASE_URL` to the exact origin students open, restart, then resend |
| "The mail service did not accept the verification email" | Gmail rejected the login — usually a stale App password or a From address that differs from `EMAIL_HOST_USER` | create a new App password, run `manage.py email_status`, then `check_smtp_delivery you@gmail.com --confirm-send` |
| Local testing without setting up Gmail | `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` prints each code and link in the `runserver` window | use it in development; switch to SMTP before real students |
| Uploaded PDFs vanish after deploy | non-persistent disk | mount a volume or use object storage |
| Everyone stuck on "Check your inbox" | no SMTP credentials on the server | see [email-setup.md](email-setup.md) |
| Long PDF upload times out | worker/request timeout | raise the timeout, or extract in smaller parts |
