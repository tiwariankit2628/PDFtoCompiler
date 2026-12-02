# Changelog

One line per release: what changed, and what a reader must watch out for.
Format: `## vX.Y.Z - YYYY-MM-DD`

## v1.1.0 - 2026-11-26

- Production pack: gunicorn, `/healthz/`, `smoke_test`, optional Sentry,
  `deploy.sh` / `rollback.sh`, systemd units, nginx config, production env template.
- Docs: VPS setup with a free HTTPS subdomain, and the update/rollback process.
- `series_sale_status` and founder-page reasons explaining why a priced series is
  not on sale yet.
- Razorpay: `razorpay_status --check`, `pack_checkouts`, `recover_pack_payment`,
  and a DEBUG-only removal of `Cross-Origin-Opener-Policy` for the checkout popup.
