# Launch plan — from laptop to live site

Written for an operator who does not want to research infrastructure. Every
choice is already made; the only things that need you personally are the ones
that require **your payment, your email and your OTP**. Everything else can be
done by following the commands below in order.

Local development (`http://127.0.0.1:8000`) keeps working the whole time. None
of this touches your Windows machine.

---

## The whole picture

```text
your laptop (dev)                    the server (live)
──────────────────                   ──────────────────
runserver + SQLite      ──deploy──▶  gunicorn + PostgreSQL + Redis
media/ in the repo                   nginx + Let's Encrypt HTTPS
                                     /var/www/parikshara/{current,shared}
```

Two folders matter on the server and you should never delete them:

| Path | What lives there |
| --- | --- |
| `/var/www/parikshara/current` | the code (a new release replaces it) |
| `/var/www/parikshara/shared` | `.env`, `media/`, `private_practice/`, `venv/` — survives every deploy |

That is why a redeploy never loses uploaded PDFs or the database password.

---

## Phase 0 — merge the code (2 minutes, do this first)

`main` is 113 commits behind the work on the review branch, and the server
clones `main`. Until the pull request is merged, a deploy installs the old app.

The repository's `main` and this branch **do not share a history**: `main` is a
single snapshot commit from before the recent work, so GitHub cannot merge them
and the pull request shows as *conflicting*. Nothing is broken — the branch is
newer and complete; `main` is simply the older copy.

Two ways forward, both fine:

* **Deploy the branch (recommended, no history surgery).** `deploy/bootstrap.sh`
  now accepts `BRANCH=`. The launch command on the next page already includes
  it, so the server installs exactly what is tested here.
* **Make `main` match later.** In GitHub: *Settings → Branches → Default branch*
  → switch to this branch, or run `git push origin HEAD:main --force` once you
  are ready to retire the old snapshot. Not required for launch.

## Phase 1 — buy a server and a free name (20 minutes, needs your card/UPI)

**One choice is pre-made for you; do not spend hours comparing.**

| What | Pick this | Why | Cost |
| --- | --- | --- | --- |
| Server | **Hostinger KVM 1** (India data centre, UPI/card) | accepts Indian payments, close to students, 4 GB RAM | ≈₹500/month |
| Alternate | DigitalOcean, Bangalore, 4 GB droplet | better dashboard, needs a card | $24/month… pick the 2 GB only if money is tight |
| Operating system | **Ubuntu 24.04 LTS** | the bootstrap script targets it | — |
| Domain name | **free DuckDNS** `yourname.duckdns.org` for now | real HTTPS today, ₹0 | ₹0 |

Specs to select: **2 vCPU, 4 GB RAM, 40 GB SSD, Ubuntu 24.04**. 2 GB will
time-out on large PDF extraction.

Then:

1. Create the DuckDNS name at <https://www.duckdns.org> (Google login).
2. Put the server's **IPv4** in *current ip* → **add domain**.
3. Add your SSH public key to the server (the provider's panel has a box for it).

**What I need from you after this step:** the DuckDNS name and the server IP.

## Phase 2 — one command builds the site (30–40 minutes)

I will send you this with your own name filled in; you paste it into an SSH
session and wait:

```bash
sudo REPO_URL=https://github.com/tiwariankit2628/PDFtoCompiler.git \
     BRANCH=arena/f58fd237-pdftocompiler \
     DOMAIN=YOURNAME.duckdns.org EMAIL=your@gmail.com \
     bash <(curl -fsSL "https://raw.githubusercontent.com/tiwariankit2628/PDFtoCompiler/arena/f58fd237-pdftocompiler/deploy/bootstrap.sh")
```

Both the script and the code come from the review branch, so what runs on the
server is exactly what was tested here. Later, after `main` is updated (see
Phase 0), drop `BRANCH=` and use the `main` raw URL.

It installs PostgreSQL, Redis, nginx, the certificate, writes `.env` with
generated secrets (printed nowhere), runs migrations, collects static files and
starts the service. Re-running it is safe.

## Phase 3 — Gmail on the server (15 minutes, needs your app password)

The laptop's network blocked SMTP; a server usually does not.

```bash
sudo nano /var/www/parikshara/shared/.env
# EMAIL_HOST_USER=you@gmail.com
# EMAIL_HOST_PASSWORD=<16 characters, no spaces>
# DEFAULT_FROM_EMAIL="PARIKSHARA <you@gmail.com>"
sudo systemctl restart parikshara
cd /var/www/parikshara/current
sudo -u parikshara ../shared/venv/bin/python manage.py email_status
sudo -u parikshara ../shared/venv/bin/python manage.py check_smtp_delivery you@gmail.com --confirm-send
```

## Phase 4 — the go-live checklist (30 minutes, browser)

In this order, and stop at the first failure:

1. `https://YOURNAME.duckdns.org/healthz/` → `{"status": "ok", "database": "ok"}`
2. `manage.py deployment_check` on the server → `No blocking item found`
3. `manage.py smoke_test --url https://YOURNAME.duckdns.org`
4. Register a real account → verification mail arrives → verify → sign in
5. Founder side: create a series, upload one paper, extract, review questions
6. Student side: the free first slot — attempt, submit, see the result
7. Razorpay **test** mode: one ₹1 purchase; confirm the paid slot unlocks

Only after all seven: tell students.

## Phase 5 — money, then your own domain (later, 1 week)

1. Buy the domain **before** Razorpay live (KYC wants a website you own).
2. Switch the site to it: `docs/domain-migration.md` (30 minutes, 3 `.env` lines).
3. Razorpay live keys → one real ₹1 payment → refund it.
4. Keep nightlies: `systemctl list-timers | grep backup`.

---

## What you actually have to do (the short list)

| # | Task | Time | Needs |
| --- | --- | --- | --- |
| 1 | Merge PR #1 | 2 min | nothing |
| 2 | Buy VPS + create DuckDNS name + add SSH key | 20 min | card/UPI |
| 3 | Send me: DuckDNS name + server IP | 1 min | — |
| 4 | Paste the bootstrap command I send | 40 min wait | — |
| 5 | Gmail App password into the server `.env` | 15 min | Gmail login |
| 6 | Walk the 7-point checklist | 30 min | browser |
| 7 | Later: domain + Razorpay live | 1 week | card/UPI |

Everything else — the commands, the settings, the checks, the fixes when
something fails — I will prepare and you copy-paste.

## If something goes wrong

* **Site does not open** → `sudo systemctl status parikshara` and `sudo tail -50
  /var/log/nginx/error.log`; send me the last 20 lines.
* **Bad deploy** → `sudo -u parikshara /var/www/parikshara/shared/repo/deploy/rollback.sh`
  returns to the previous release, data untouched.
* **Certificate expired** → `sudo certbot renew --dry-run` then `sudo certbot renew`.

## Cost of the first month

| Item | Cost |
| --- | --- |
| VPS, 4 GB | ≈₹500 |
| DuckDNS name | ₹0 |
| Let's Encrypt certificate | ₹0 |
| Gmail SMTP | ₹0 |
| Domain (later) | ₹400–1,300 / year |
| Razorpay | per-transaction fee only |
MD
