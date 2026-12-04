# Legal pages: terms, privacy, refund

Three public pages exist so a payment provider can review the business before
it enables live payments:

| URL | Template | Purpose |
| --- | --- | --- |
| `/terms/` | `templates/core/terms.html` | who sells, eligibility, payments, content rights, liability, jurisdiction |
| `/privacy/` | `templates/core/privacy.html` | what data is collected, why, who receives it, retention, rights, grievance officer |
| `/refund-policy/` | `templates/core/refund_policy.html` | free first test, when refunds are given, when they are not, how to ask |

All three are reachable without signing in, linked from the footer of every
page, and linked to each other.

## Changing the facts

The pages never hard-code the seller. Every legal fact comes from the
environment, so a wrong address is a one-minute fix on the server:

```env
POLICY_ENTITY_NAME="Parikshara"          # trading name
POLICY_OWNER_NAME="Ankit Tiwari"         # proprietor / legal person
POLICY_ADDRESS="Bihar, India"            # must match KYC documents
POLICY_JURISDICTION="Patna, Bihar"       # courts named in the terms
POLICY_PHONE=""                          # optional
POLICY_GSTIN=""                          # optional, printed when set
POLICY_REFUND_WINDOW_DAYS=7              # days to request a refund
```

`POLICY_EFFECTIVE_DATE` sets the "last updated" line; leave it unset and the
server's current date is shown. See `apps/core/context_processors.py`
(`POLICY`) and `config/settings.py` for the defaults.

```bash
sudo -u parikshara nano /var/www/parikshara/shared/.env
sudo systemctl restart parikshara
curl -s https://parikshara.in/terms/ | grep -o "Last updated [0-9-]*"
```

## What a payment provider looks for

- the seller's name and address on the site, matching the KYC documents;
- a reachable contact address (footer and `/contact/`);
- prices visible (already at `/payments/plans/`);
- terms, privacy and refund policy linked from every page;
- a refund path a customer can actually follow.

## Not legal advice

These pages are written to industry-standard wording so a review passes and a
student understands the deal. They are not a substitute for a lawyer. Before
taking large amounts of money, have a local advocate or CA read them once — the
usual charge is small compared with the risk.
