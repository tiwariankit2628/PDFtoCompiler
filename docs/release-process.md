# Shipping an update to a live site

There are two kinds of change, and they must not be confused:

| Change | How it ships | Downtime |
| --- | --- | --- |
| New series, slot, PDF, answer keys, price of a series | Founder / admin screens - **no deploy** | none |
| Code, template, CSS, database field, new page, pack prices in `packs.py` | release below | seconds |

## The loop

```text
feature branch -> tests pass -> merge to main -> git tag v1.0.5 -> deploy.sh v1.0.5
-> smoke test -> watch Sentry for 15 minutes -> changelog entry
```

Deploy **tags**, never branches. `git tag -a v1.0.5 -m "Series: sale reasons"` then
`git push origin v1.0.5`.

## Release checklist

1. Tests green locally (`manage.py test`) and the templates render.
2. `CHANGELOG.md` line: what changed, what could break.
3. Release notes say whether a **migration** is included.
4. If a migration or data change is included: take a database dump first.
5. Deploy: `deploy.sh v1.0.5` (it runs `deployment_check`, health check and
   `smoke_test`, and rolls back by itself if any of them fails).
6. `smoke_test --url https://your-domain` from your laptop as well.
7. Hard refresh the site in a browser (`Ctrl + F5`) and confirm the new static
   version is served.
8. Watch Sentry and `journalctl -u parikshara -f` for 15 minutes.
9. Announce in the changelog page / WhatsApp group if the change is visible.
10. Keep the previous two releases on disk for a week.

## Rollback

```bash
cd /var/www/parikshara
sudo -u parikshara ./shared/repo/deploy/rollback.sh
```

That points `current` at the previous release, restarts, and waits for
`/healthz/`. **Code rolls back; a database schema does not.** So:

- Never ship a destructive migration (drop/rename column) in the same release as
  the code that stops using it.
- Safe order: add the new column -> ship code that writes both -> backfill with a
  command -> ship code that reads the new one -> drop the old column later.
- If a bad migration already ran, fix **forward** with a new migration; do not
  hand-edit the production schema at night.

## Migrations and data

```bash
cd /var/www/parikshara/current
sudo -u parikshara ../shared/venv/bin/python manage.py migrate --plan   # read this first
```

For data fixes write a management command with `--dry-run`, an audit log entry,
and idempotent behaviour, exactly like `recover_pack_payment`. Test it on a copy
of the production database, never directly on production.

## Environment changes

`.env` lives at `/var/www/parikshara/shared/.env`, outside every release, so a
rollback never restores old secrets. After editing it:

```bash
sudo systemctl restart parikshara parikshara-celery parikshara-beat
```

Nothing in the app re-reads environment variables at runtime.

## Static files and the browser cache

`collectstatic` writes a new hashed manifest on every release, so a hard refresh
is usually enough. If an old stylesheet still appears, the user is on a cached
page: the fix is a version query string (`?v=`) or asking for `Ctrl + F5`, not a
code change.

## Background jobs

`parikshara-celery` and `parikshara-beat` run with `CELERY_ALWAYS_EAGER=False` in
production. A release restarts them; check `journalctl -u parikshara-celery -n 50`
afterwards. If you cannot run workers yet, the expiry commands
(`expire_series_attempts`, `expire_practice_attempts`,
`expire_classroom_attempts`) can run from cron every minute as a fallback.

## Freeze windows

No deploys:

- two hours before a scheduled test unlocks, and until it closes;
- while students are taking a series test;
- during a payment campaign or a support backlog;
- on the day you switch Razorpay to live money.

Fix-forward is still allowed for a SEV-1 during a freeze; a cosmetic change is not.

## Who to call when it breaks

1. `systemctl status parikshara` and `journalctl -u parikshara -n 100`.
2. `curl -i http://127.0.0.1:8001/healthz/`.
3. Sentry: new error type? same release tag?
4. If the release caused it: `rollback.sh`.
5. If it is data: `pack_checkouts` / `series_sale_status` / the relevant command,
   then a `--dry-run` repair.
6. Write the one-page incident note the same day: impact, timeline, cause, permanent
   fix with a date.
