# Moving from the free subdomain to your own domain

Launch on `yourname.duckdns.org` first; a domain is a **later, 30-minute**
switch, not a blocker. Buy one when you are ready for real money or real
students — the exact triggers are below.

## When a domain is actually required

| Trigger | Needed? | Why |
| --- | --- | --- |
| Local development, testing the flow | No | `http://127.0.0.1:8000` |
| Inviting the first few students in test mode | No | a free `duckdns.org` name already has HTTPS |
| Teaching people the address | Recommended | `parikshara.in` is easier to say and remember than a duckdns name |
| **Razorpay live payments (KYC)** | **Yes** | the review expects a website on a domain you control; a free subdomain is often rejected |
| Email landing in the inbox | Recommended | your own domain lets you publish SPF/DKIM/DMARC |
| Google indexing / brand | Recommended | subdomains are indexed, but people search brands |

Rule of thumb: **buy it at least a week before Razorpay go-live**, because KYC
review takes a few days. Until then the free name is fine.

## What to buy

| Option | Typical price | Notes |
| --- | --- | --- |
| `.in` (e.g. `parikshara.in`) | ₹400–800 / year | cheap, India-facing, fine for KYC |
| `.com` | ₹900–1,300 / year | most familiar, better renewal stability |
| `.online` / `.site` | ₹200–400 first year | check the **renewal** price, it often jumps |

Buy from Cloudflare Registrar (sells at cost) or any registrar you trust
(Hostinger, BigRock, Namecheap). Use Cloudflare's **free DNS** either way.

Do not buy hosting or email bundles you do not need; Gmail SMTP stays free.

## The switch (about 30 minutes)

1. **DNS** — at your DNS provider:
   ```text
   A     @      <server IPv4>
   A     www    <server IPv4>
   ```
2. **nginx** — on the server:
   ```bash
   sudo sed -i 's/yourname.duckdns.org/parikshara.in/g' /etc/nginx/sites-available/parikshara
   sudo nginx -t && sudo systemctl reload nginx
   ```
3. **Certificate** for the new name (the old one can stay too):
   ```bash
   sudo certbot --nginx -d parikshara.in -d www.parikshara.in
   ```
4. **`.env`** — three lines, then restart:
   ```text
   ALLOWED_HOSTS=parikshara.in,www.parikshara.in
   CSRF_TRUSTED_ORIGINS=https://parikshara.in,https://www.parikshara.in
   PUBLIC_BASE_URL=https://parikshara.in
   ```
   ```bash
   sudo systemctl restart parikshara
   ```
   Miss `PUBLIC_BASE_URL` and every verification link points at the old name;
   miss `ALLOWED_HOSTS` and Django answers `400 Bad Request`.
5. **Verify**:
   ```bash
   curl -s https://parikshara.in/healthz/
   cd /var/www/parikshara/current
   sudo -u parikshara ../shared/venv/bin/python manage.py deployment_check
   sudo -u parikshara ../shared/venv/bin/python manage.py smoke_test --url https://parikshara.in
   ```
6. Keep the duckdns name for a week and add a permanent redirect in nginx so
   old links (already mailed to students) keep working:
   ```nginx
   server { listen 443 ssl; server_name yourname.duckdns.org;
            return 301 https://parikshara.in$request_uri; }
   ```

## Email after the switch

Sending from `@gmail.com` is still legitimate: Gmail signs those messages, so
SPF/DKIM pass and the From address matches the visible domain. Keep
`EMAIL_HOST_USER` = `DEFAULT_FROM_EMAIL` — the app refuses a mismatch, because
Gmail rejects it.

A `support@yourdomain.com` mailbox needs Google Workspace (paid) or a
transactional provider. Not needed to launch; add it when you want replies on
your own domain.

## Things people forget

- Domain renewals are yearly; a lapsed domain takes the site and every emailed
  verification link with it. Turn on auto-renew.
- Update Razorpay's webhook URL to the new domain, or payments stop confirming.
- Update the Google OAuth redirect URI (`https://parikshara.in/auth/google/callback/`)
  if Google sign-in is on.
- Keep `PUBLIC_BASE_URL` on one canonical name (no `www`) so cookies and links
  do not split between two hosts.
