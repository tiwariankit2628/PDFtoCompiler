"""The branded HTML part must never replace the working plain-text mail."""
import re
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

User = get_user_model()


@override_settings(
    PUBLIC_BASE_URL="https://learn.example.test",
    DEFAULT_FROM_EMAIL="sender@example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class BrandedEmailTests(TestCase):
    def html_body(self, index=0):
        message = mail.outbox[index]
        alternatives = {mimetype: content for content, mimetype in message.alternatives}
        self.assertIn("text/html", alternatives, "the branded part was not attached")
        return alternatives["text/html"]

    def test_the_verification_mail_carries_a_branded_html_part(self):
        self.client.post(reverse("accounts:register"), {
            "first_name": "New", "last_name": "Learner", "username": "branded",
            "email": "branded@example.test", "role": "STUDENT", "target_exam": "JEE",
            "password": "StrongPassword123!", "confirm_password": "StrongPassword123!",
        }, HTTP_HOST="testserver")
        self.assertEqual(len(mail.outbox), 1)

        html = self.html_body()
        self.assertIn("Your verification code", html)
        self.assertIn("Confirm my email", html)
        # The logo has to be absolute, or an inbox shows a broken image.
        self.assertIn("https://learn.example.test/static/brand/parikshara-logo.png", html)
        # The code in the HTML part is the same code the plain-text part carries.
        plain = mail.outbox[0].body
        code = re.search(r"is (\d{6})\b", plain).group(1)
        self.assertIn(code, html)

    def test_the_verification_mail_still_works_as_plain_text(self):
        self.client.post(reverse("accounts:register"), {
            "first_name": "New", "last_name": "Learner", "username": "plaintext",
            "email": "plaintext@example.test", "role": "STUDENT", "target_exam": "JEE",
            "password": "StrongPassword123!", "confirm_password": "StrongPassword123!",
        }, HTTP_HOST="testserver")
        plain = mail.outbox[0].body
        self.assertIn("verification code is", plain)
        self.assertNotIn("testserver", plain)
        self.assertTrue(re.search(r"https://learn\.example\.test/\S+", plain))

    def test_password_reset_mail_carries_the_same_branding(self):
        User.objects.create_user("resetme", email="resetme@example.test",
                                 password="StrongPassword123!")
        self.client.post(reverse("accounts:password_reset"), {"email": "resetme@example.test"})
        self.assertTrue(mail.outbox, "no reset mail was sent")
        html = self.html_body()
        self.assertIn("Choose a new password", html)
        self.assertIn("parikshara-logo.png", html)
        # And the plain part still carries the working link.
        path = urlsplit(re.search(r"https://\S+", mail.outbox[0].body).group(0)).path
        self.assertIn(path, html)
