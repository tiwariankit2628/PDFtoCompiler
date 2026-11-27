# Taking PARIKSHARA live on a ₹1,500/month VPS

No domain yet, and that is fine: a **free subdomain with real HTTPS** gets you a
working site today, and you can point your own domain at it later without
redeploying. Total cost here is roughly **₹450–700/month**.

> Buy a paid domain before you switch Razorpay to **live** money: KYC expects a
> business website, and verification emails land better with SPF/DKIM on a domain
> you own. For test mode and early students, the free subdomain is enough.

## 0. The one-command path

Steps 2-8 below are automated by `deploy/bootstrap.sh`. On a fresh Ubuntu 24.04
box, with the DNS name already pointing at it:

```bash
sudo REPO_URL=https://github.com/<you>/PDFtoCompiler.git \
     DOMAIN=yourname.duckdns.org EMAIL=you@example.com \
     bash deploy/bootstrap.sh
```

It installs the packages, creates the app user, PostgreSQL and Redis, writes a
production `.env` with generated secrets (nothing is printed), installs systemd
and nginx, issues the certificate, runs the first release and sets up nightly
backups. It is safe to re-run. Read the rest of this page to understand what it
did, or to do it by hand.

## 1. What to rent

| Item | Pick | Approx cost |
| --- | --- | --- |
| VPS | 2 vCPU, 4 GB RAM, 40 GB SSD, Ubuntu 24.04 (Hetzner CX22, DigitalOcean, Hostinger KVM1) | ₹420–800/mo |
| Free HTTPS name | DuckDNS `yourname.duckdns.org` (or a ₹700/yr `.in` domain) | ₹0 |
| PostgreSQL + Redis | same VPS (fine to ~2,000 users) | ₹0 |
| Backups | `pg_dump` to Cloudflare R2 / Backblaze B2 free tier | ₹0 |
| Monitoring | Sentry free tier + BetterStack free tier | ₹0 |

Pick a region close to your students if the price is the same (DigitalOcean
Bangalore, Hostinger India). Otherwise EU is acceptable for text-based tests.

## 2. Base packages

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3.12 python3.12-venv python3-pip git nginx \
    postgresql redis-server certbot python3-certbot-nginx ufw curl
sudo ufw allow OpenSSH && sudo ufw allow 'Nginx Full' && sudo ufw enable
```

Create the unprivileged user that owns the app:

```bash
sudo adduser --disabled-password --gecos "" parikshara
sudo usermod -aG www-data parikshara
```

## 2a. Buying a domain (and what HTTPS actually is)

A domain gives you the **name**; HTTPS comes from a **certificate** on the server.
Nothing about buying a domain creates HTTPS by itself, and no registrar's paid
"SSL certificate" is needed: Let's Encrypt (via `certbot` or Caddy) is free,
trusted by every browser, and renews automatically.

What a domain does buy you: a stable address for Razorpay KYC, SPF/DKIM email
sender reputation, and a link students can trust.

Practical buying notes:

- Watch the **renewal** price, not the first-year teaser. GoDaddy-style offers of
  EUR 4-5 for year one often renew at 3-5x that.
- Cloudflare Registrar or Porkbun/Namecheap sell at close to cost; a `.in` is
  usually cheaper than a `.com` for an Indian audience.
- Decline the upsells: "SSL certificate", "website builder", "site lock".
  You need only the registration (domain privacy is free at most registrars and
  paid at some).
- After buying, either point the domain's nameservers at Cloudflare (free plan:
  CDN, WAF, DNS, hides the server IP) or add a plain `A` record to the VPS IP.
- On the server, one command issues and renews the certificate:

```bash
sudo certbot --nginx -d parikshara.com -d www.parikshara.com
sudo certbot renew --dry-run        # proves auto-renewal works
```

Then change three values in `shared/.env` and restart: `ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL`. No code change, no redeploy.

## 3. Free HTTPS name

Create `yourname.duckdns.org` at <https://www.duckdns.org>, point it at the VPS
IP, then:

```bash
sudo certbot --nginx -d yourname.duckdns.org
```

Later, when you buy `parikshara.in`, add an `A` record to the same IP, run
certbot for the new name, and change three env values (`ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `PUBLIC_BASE_URL`). Nothing else moves.

## 4. Database and Redis

```bash
sudo -u postgres psql -c "CREATE USER parikshara WITH PASSWORD 'long-password-here';"
sudo -u postgres psql -c "CREATE DATABASE parikshara OWNER parikshara;"
sudo -u postgres psql -c "ALTER USER parikshara CREATEDB;"   # only for running the test suite on the server
sudo -u postgres psql -c "ALTER SYSTEM SET timezone = 'UTC';"
sudo systemctl restart postgresql

sudo sed -i 's/^# maxmemory .*/maxmemory 256mb/' /etc/redis/redis.conf
sudo sed -i 's/^# maxmemory-policy .*/maxmemory-policy allkeys-lru/' /etc/redis/redis.conf
sudo systemctl restart redis-server
```

## 5. The app directories

```bash
sudo mkdir -p /var/www/parikshara/{releases,shared}
sudo chown -R parikshara:www-data /var/www/parikshara
sudo -u parikshara git clone https://github.com/<you>/PDFtoCompiler.git /var/www/parikshara/shared/repo
```

Generate the secrets once and paste them into `shared/.env`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(64))"                    # SECRET_KEY
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # FOUNDER_TOTP_ENCRYPTION_KEY
```

Copy `deploy/env.production.example` from the repo to `/var/www/parikshara/shared/.env`,
fill every value, then `sudo chmod 600` and `sudo chown parikshara` it. Back the
file up in a password manager: losing `SECRET_KEY` signs everyone out and losing
`FOUNDER_TOTP_ENCRYPTION_KEY` locks the founder area.

## 6. Services

```bash
sudo cp /var/www/parikshara/shared/repo/deploy/systemd/parikshara*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now parikshara parikshara-celery parikshara-beat
```

The web unit runs gunicorn on `127.0.0.1:8001`; nginx is the only public listener.

## 7. nginx

```bash
sudo cp /var/www/parikshara/shared/repo/deploy/nginx/parikshara.conf /etc/nginx/sites-available/parikshara
sudo sed -i 's/parikshara.example/YOURNAME.duckdns.org/g' /etc/nginx/sites-available/parikshara
sudo ln -s /etc/nginx/sites-available/parikshara /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

## 8. First release

```bash
cd /var/www/parikshara
sudo -u parikshara REPO_URL=https://github.com/<you>/PDFtoCompiler.git ./shared/repo/deploy/deploy.sh v1.0.0
```

`deploy.sh` clones, installs, migrates, collects static, runs
`deployment_check`, swaps `current`, restarts, waits for `/healthz/`, then runs
`manage.py smoke_test`. If any step fails it keeps or restores the previous
release.

## 9. Backups that actually restore

```bash
sudo mkdir -p /var/backups/parikshara && sudo chown parikshara /var/backups/parikshara
sudo -u parikshara crontab -e
```

```cron
15 2 * * * pg_dump -Fc parikshara > /var/backups/parikshara/db-$(date +\%F).dump
30 2 * * * tar czf /var/backups/parikshara/media-$(date +\%F).tar.gz -C /var/www/parikshara/shared media private_practice
45 2 * * * find /var/backups/parikshara -type f -mtime +7 -delete
```

Then copy those files off the VPS (R2/B2 with `rclone`) — a backup that lives only
on the same disk is not a backup. **Restore it once, by hand, this month:**

```bash
createdb -U parikshara parikshara_restore_test
pg_restore -d parikshara_restore_test /var/backups/parikshara/db-YYYY-MM-DD.dump
psql -U parikshara -d parikshara_restore_test -c "select count(*) from accounts_user;"
dropdb -U parikshara parikshara_restore_test
```

## 10. After the site is up

1. `sudo -u parikshara /var/www/parikshara/shared/venv/bin/python /var/www/parikshara/current/manage.py smoke_test --url https://YOURNAME.duckdns.org`
2. Register a real account, receive the verification email in an outside inbox.
3. `manage.py setup_founder` for the founder account (see founder-dashboard.md).
4. Set `SENTRY_DSN` and confirm an error appears in Sentry.
5. Add the Razorpay webhook once the URL is public: see
   [razorpay-setup.md](razorpay-setup.md). Keep `ALLOW_TEST_PAYMENT_CREDITS=False`
   unless you are deliberately testing payments on that database.

## 11. Where the money goes later

| Users | Change |
| --- | --- |
| 0–2,000 | this single VPS is enough |
| 2,000–10,000 | move PostgreSQL to a managed service, add a second app node behind nginx |
| 10,000+ | managed Redis, object storage for uploads, read replica for reporting, load test |
