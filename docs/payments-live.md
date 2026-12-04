# Taking real money: Razorpay live mode

The site starts in **test mode** and refuses live keys. Test mode is safe to
play with; it can never charge a card. Live mode is one environment change away
once the checklist below is done.

## The two modes

| `PAYMENTS_MODE` | Accepted key | Sandbox credits | What it means |
| --- | --- | --- | --- |
| `test` (default) | `rzp_test_…` only | must be **ON** | sandbox money, sandbox access; a disposable database |
| `live` | `rzp_live_…` only | must be **OFF** | real money, real access for real students |

Anything else closes checkout: a live key in test mode, a test key in live mode,
a placeholder secret, or a missing webhook secret. Closing is the safe
direction — the site keeps working, checkout does not open.

Check the current state any time:

```bash
sudo -u parikshara /var/www/parikshara/shared/venv/bin/python \
  /var/www/parikshara/current/manage.py razorpay_status
```

It prints the mode, both gates, and the exact webhook URL to register.

## Before switching on

1. **KYC approved** in the Razorpay dashboard — live keys appear only after it.
2. **Legal pages live**: `/terms/`, `/privacy/`, `/refund-policy/` return 200 and
   the seller's name and address match the KYC documents (see
   `docs/legal-pages.md`).
3. **Prices checked** at `/payments/plans/` — that is what a student is charged.
4. **A test-mode payment already worked** end to end, so the flow itself is not
   the open question.

## The switch

```bash
sudo -u parikshara nano /var/www/parikshara/shared/.env
```

```env
PAYMENTS_MODE=live
ALLOW_TEST_PAYMENT_CREDITS=False
RAZORPAY_KEY_ID=rzp_live_xxxxxxxxxxxx
RAZORPAY_KEY_SECRET=xxxxxxxxxxxx
RAZORPAY_WEBHOOK_SECRET=xxxxxxxxxxxx
```

```bash
sudo systemctl restart parikshara
```

```bash
sudo -u parikshara /var/www/parikshara/shared/venv/bin/python \
  /var/www/parikshara/current/manage.py deployment_check
```

Both new checks must be green: *Live payments use a live Razorpay key* and
*Live payments have a Razorpay webhook secret*.

## The webhook

In the Razorpay dashboard → **Settings → Webhooks**, add:

| Field | Value |
| --- | --- |
| URL | `https://parikshara.in/payments/razorpay/webhook/` |
| Secret | the same string as `RAZORPAY_WEBHOOK_SECRET` |
| Events | `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`, `subscription.charged`, `subscription.cancelled`, `subscription.completed`, `subscription.halted` |

`razorpay_status` prints this list ready to copy. Without the webhook, a payment
can be captured at Razorpay and never unlock the test, so treat a missing secret
as a hard stop.

## The first real payment

1. Register a student account you control.
2. Buy the cheapest series with your own UPI or card — ₹1 of real money is the
   only honest test.
3. Confirm: the tests unlock, the billing page shows the payment, and
   `journalctl -u parikshara | grep -i webhook` shows a verified event.
4. **Refund it** from the Razorpay dashboard. The entitlement should be revoked
   and the checkout marked refunded. This proves the refund path students will
   actually use.
5. Watch the next morning's backup and one more real purchase by a friend
   before announcing anything.

## Rolling back

Set `PAYMENTS_MODE=test`, restore the `rzp_test_` keys, `ALLOW_TEST_PAYMENT_CREDITS=True`
**only** on a disposable database, and restart. Existing paid entitlements stay
untouched; checkout simply stops taking new money.

Never set `ALLOW_TEST_PAYMENT_CREDITS=True` on the live database: sandbox credits
would grant access without a payment.
