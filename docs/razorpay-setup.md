# Razorpay: from keys to a verified test payment

The code for checkout, server-side verification, webhooks, refunds and
reconciliation already exists in `apps/payments`. What it needs is **credentials**
and a **publicly reachable webhook URL**. This page is the exact order to do it.

Current limit, by design: this build accepts **`rzp_test_` keys only**. Live keys
are refused until the checklist at the bottom is genuinely complete.

## 1. Create the account and the test keys

1. Sign up at <https://dashboard.razorpay.com/signup> (email + phone, no KYC).
2. At the top of the dashboard switch the toggle to **Test Mode**. Test keys
   only exist in this mode.
3. Left sidebar: **Account & Settings → API Keys → Generate Test Key**.
   - **Key ID** looks like `rzp_test_XXXXXXXXXXXXXXXX`
   - **Key Secret** is shown **once**, behind a "reveal/copy" button. Copy it now;
     if it is lost, generate a new key pair instead of guessing.
   - Ignore the "Key Id"/"Key Secret" fields under Live Mode - this build refuses them.
4. Webhook: **Account & Settings → Webhooks → Add New Webhook**. URL, secret and
   events are in step 3 below. You can skip this while testing on localhost and
   add it when the site has a public HTTPS origin.

KYC (PAN, bank account, business proof) is required only for live payments, not
for test mode. Test keys work immediately after signup.

## 2. Put the keys in `.env`

```powershell
cd A:\PROJECTS\PDFtoCompiler
.\venv\Scripts\python.exe tools\configure_razorpay.py
```

The helper asks for the Key ID (visible), the Key Secret (hidden) and the webhook
secret (hidden), backs up `.env`, and enables `ALLOW_TEST_PAYMENT_CREDITS=True`
when `DEBUG` is on so the sandbox checkout gate opens. It refuses live keys.

Then restart the server and check:

```powershell
.\venv\Scripts\python.exe manage.py razorpay_status
```

You want `key mode: test`, `key secret: set`, `webhook secret: set`,
`checkout gate: open`. The command also prints the exact webhook URL for your
installation and lists the products on sale.

Add `--check` to ask Razorpay whether the key pair is actually accepted. It makes
one read-only API call, prints only the exception *type* on failure, and never
echoes a secret:

```powershell
.\venv\Scripts\python.exe manage.py razorpay_status --check
```

## 3. Register the webhook

Razorpay cannot reach `127.0.0.1`. Use the real domain, or a tunnel while testing:

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
# or: ngrok http 8000
```

Take the public URL it prints, put it in `PUBLIC_BASE_URL`, restart, and read the
webhook URL back from `razorpay_status`. It looks like
`https://your-site/payments/razorpay/webhook/`.

In the dashboard:

| Field | Value |
| --- | --- |
| Webhook URL | the URL printed by `razorpay_status` |
| Secret | the same string you gave as `RAZORPAY_WEBHOOK_SECRET` |
| Active events | `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`, `subscription.charged`, `subscription.cancelled`, `subscription.completed`, `subscription.halted` |

A wrong secret is not a silent failure: the endpoint checks the signature over
the raw body and answers **400**, and it answers **503** when the webhook gate is
closed.

**A local test does not need the webhook.** When the Razorpay window closes, the
browser posts the payment id, order id and signature to `/payments/packs/checkout/<ref>/verify/`,
which verifies the signature and re-reads the payment from Razorpay before granting
anything. The webhook matters for the cases the browser cannot cover: a closed tab,
a refund issued from the dashboard, or a subscription charge. Add it before real
students pay.

## 4. Test one payment end to end

1. Sign in as a student who has used the free allowance.
2. Open **Pricing** → a pack (for example the ₹299 PDF pack) → accept the terms.
3. The Razorpay window opens with a **test** key. Use:
   - Card `4111 1111 1111 1111`, any future expiry, CVV `123`, OTP `1234`
   - or UPI id `success@razorpay`
   - failure card: `4000 0000 0000 0002`

   The test card sometimes stops on **"Securely saving your card"**, which is
   Razorpay's card-on-file (tokenisation) step. That OTP goes to the **real phone
   registered on the Razorpay account**, not to a test inbox, so `1234` fails
   there. Press **Skip OTP** and continue - the payment still completes. To avoid
   the screen entirely, use UPI id `success@razorpay` instead of a card.

   The surest route in test mode is **Netbanking** or **Wallet**: pick any bank or
   wallet and Razorpay shows its mock page with **Success** and **Failure**
   buttons - no card, no OTP, no international-card check. Choose Success.

   If the UPI tab shows only a QR code, the "Enter UPI ID" field is hidden at high
   browser zoom: press `Ctrl + 0` (or `Ctrl + -`). Never scan that QR with a real
   UPI app - test QR codes only work inside the test checkout.

   If Razorpay answers **"International cards are not supported"**, the `4111`
   test card has a US BIN and your account has international payments off. Use UPI
   `success@razorpay`, or the domestic Mastercard `5267 3181 8797 5449` (any future
   expiry, CVV `123`, OTP `1234`).

4. On success the credit appears on the account, and a `PackPayment` row plus an
   audit entry are written.
5. Open the dashboard → Payments: the payment is captured and its `order_id`
   matches the checkout reference in your database.

Cross-check the server side; a browser callback alone must never grant access:

```powershell
.\venv\Scripts\python.exe manage.py razorpay_status
.\venv\Scripts\python.exe manage.py reconcile_pack_checkout --help
```

## 5. Refunds and reconciliation

Refund from the Razorpay dashboard. `refund.processed` reaches the webhook, the
payment is marked refunded and unused access is suspended. If a webhook was
missed while the server was down, reconcile:

```powershell
.\venv\Scripts\python.exe manage.py reconcile_pack_checkout <checkout-reference>
.\venv\Scripts\python.exe manage.py reconcile_practice_checkout <checkout-reference>
```

Both commands re-read the payment from Razorpay and never invent a capture.

## 5a. "Razorpay shows Captured, but the student got no credit"

That happens when the checkout window is closed before the browser sends its
confirmation. The dashboard is the truth; the site still needs to verify it.

```powershell
.\venv\Scripts\python.exe manage.py pack_checkouts
```

Every recent checkout is listed with its local status and provider order. If one
stays **Created** while the dashboard shows a **Captured** payment, finish it from
the server - the payment is re-read from Razorpay and must pass the same order,
amount, currency, capture and refund checks as a normal callback:

```powershell
.\venv\Scripts\python.exe manage.py recover_pack_payment <reference> pay_XXXXXXXXXXXX
```

Add `--dry-run` to see whether it would grant, and `recover_pack_payment` refuses
to grant twice. This is a recovery tool, not a licence to skip verification: a
payment for a different order, amount or currency is rejected.

The permanent fix for this class of problem is the webhook in step 3: it records
the capture even when the student's browser never comes back.

## 6. Going live — a decision, not a switch

Before real money, all of this must be true. Until then the live key is rejected
by `gateway_ready()` and the checkout page shows that it is not configured.

- [ ] Razorpay **KYC approved** and the account switched to Live Mode.
- [ ] Live keys generated; `RAZORPAY_KEY_SECRET` and `RAZORPAY_WEBHOOK_SECRET`
      stored in the deployed environment, never in Git.
- [ ] **Code change** to accept `rzp_live_` keys behind an explicit, documented
      acknowledgement (this build refuses them deliberately).
- [ ] `DEBUG=False`, HTTPS origin, `ALLOW_TEST_PAYMENT_CREDITS=False`. Test
      credits must never exist on production data.
- [ ] `PUBLIC_BASE_URL` pointing at the real domain and the live webhook verified.
- [ ] A **₹1 real payment** made and refunded from the dashboard, with the
      database checked both times.
- [ ] Refund policy, contact details and business identity visible on the site
      (Razorpay checks these), plus GST/invoice handling if it applies to you.
- [ ] Database backup taken immediately before the switch.

Do not enable real payments while any box is unticked. The application-level
checks in this repository have not been validated against live provider
behaviour.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `checkout gate: closed` | missing/invalid keys, or `ALLOW_TEST_PAYMENT_CREDITS=False` | rerun the helper, restart, check again |
| "Razorpay test mode is not configured" on the pricing page | same as above | same |
| Razorpay window shows "Authentication failed" | wrong key secret for that key id | regenerate the key pair, update `.env`, restart |
| Webhook returns 503 | `RAZORPAY_WEBHOOK_SECRET` empty or gate closed | set the secret, restart |
| Webhook returns 400 | secret mismatch, or a proxy rewrote the body | copy the secret exactly; disable body rewrite |
| Order created, payment captured, no credit | verification failed on amount/currency, or the user's account is unverified | read the audit log; the pack requires a verified account |
| Credit given twice | should be impossible: webhook event ids and payments are idempotent | check `WebhookEvent` rows before assuming a bug |
| Razorpay window goes blank, then "Payment could not be completed" | a failed attempt inside the same order; the window kept a dead frame | close it, then either Retry (the order lives ~15 minutes) or start a fresh checkout |
| A blank `about:blank` window opens for **every** payment method | the card/bank page is a popup that Razorpay opens and then navigates; an extension, a popup blocker or `Cross-Origin-Opener-Policy` stops it | on a sandbox `DEBUG=True` already drops that header; still blank in Incognito means an extension/network block - allow popups for the site, disable the blocker, or check that `https://checkout.razorpay.com/v1/checkout.js` opens in a tab |
| Live key pasted | refused by design | use test keys until the live checklist is done |
