"""Analytics after a yes, verification tags only when a value exists.

Under India's DPDP Act a measurement cookie needs consent, so gtag.js must not be
in the HTML before the visitor agrees — and it must never appear on a page behind
a login, where a student is answering a paper.
"""
from django.test import TestCase, override_settings

GA4 = "G-TEST12345"
GSC = "google-verify-token"
BING = "bing-verify-token"


@override_settings(PUBLIC_BASE_URL="https://learn.example.test",
                   CANONICAL_HOST="learn.example.test",
                   GA4_MEASUREMENT_ID=GA4, GA4_CONSENT_REQUIRED=True,
                   GOOGLE_SITE_VERIFICATION=GSC, BING_SITE_VERIFICATION=BING)
class ConsentTests(TestCase):
    def test_no_measurement_script_before_consent(self):
        html = self.client.get("/").content.decode()
        self.assertNotIn("googletagmanager.com/gtag/js", html)
        self.assertIn('id="analytics-consent"', html)
        self.assertIn("js/analytics-consent.js", html)
        self.assertIn(f'data-ga4="{GA4}"', html)

    def test_the_banner_offers_both_answers(self):
        html = self.client.get("/").content.decode()
        self.assertIn("data-consent-allow", html)
        self.assertIn("data-consent-deny", html)

    def test_the_privacy_page_can_reset_the_choice(self):
        html = self.client.get("/privacy/").content.decode()
        self.assertIn('id="reset-analytics-consent"', html)
        self.assertIn("Allow analytics", html)

    @override_settings(GA4_CONSENT_REQUIRED=False)
    def test_analytics_loads_immediately_only_when_consent_is_waived(self):
        html = self.client.get("/").content.decode()
        self.assertIn("googletagmanager.com/gtag/js", html)
        self.assertNotIn('id="analytics-consent"', html)

    def test_a_page_behind_a_login_is_never_measured(self):
        response = self.client.get("/auth/login/")
        self.assertEqual(response.status_code, 200, "the login page must exist for this test to mean anything")
        html = response.content.decode()
        self.assertNotIn("googletagmanager.com/gtag/js", html)
        self.assertNotIn('id="analytics-consent"', html)

    def test_the_verification_tags_render_where_they_belong(self):
        html = self.client.get("/").content.decode()
        self.assertIn(f'name="google-site-verification" content="{GSC}"', html)
        self.assertIn(f'name="msvalidate.01" content="{BING}"', html)

    @override_settings(GOOGLE_SITE_VERIFICATION="", BING_SITE_VERIFICATION="")
    def test_empty_verification_values_render_nothing(self):
        html = self.client.get("/").content.decode()
        self.assertNotIn("google-site-verification", html)
        self.assertNotIn("msvalidate.01", html)
