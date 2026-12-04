"""Support can confirm an address without an inbox, and the action is audited."""
from unittest.mock import patch

import pyotp
from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret
from apps.core.models import AuditLog, FounderAccess

TEST_KEY = Fernet.generate_key().decode()
TEST_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticFounderPassword987!"


@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=TEST_KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FounderAccountVerifyTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("owner-verify", "owner-verify@example.test", PASSWORD)
        self.student = User.objects.create_user("stuck-student", "stuck@example.test", PASSWORD, role="STUDENT")
        User.objects.filter(pk=self.student.pk).update(verification_required=True, is_verified=False)
        self.actor = User.objects.create_user("verified-student", "verified@example.test", PASSWORD, role="STUDENT")
        self.student.refresh_from_db()
        FounderAccess.objects.create(user=self.owner, is_enabled=True,
                                     encrypted_totp_secret=encrypt_secret(TEST_SECRET))

    def unlock(self):
        self.client.force_login(self.owner)
        code = pyotp.TOTP(TEST_SECRET).at(int(timezone.now().timestamp()))
        with patch("apps.core.founder_security.timezone.now", return_value=timezone.now()):
            return self.client.post(reverse("founder:verify"), {"password": PASSWORD, "code": code})

    def action(self, account=None):
        return self.client.post(reverse("founder:account_verify", args=[(account or self.student).pk]))

    def test_support_can_confirm_an_address_and_the_action_is_audited(self):
        self.assertEqual(self.unlock().status_code, 302)
        page = self.client.get(reverse("founder:account_detail", args=[self.student.pk]))
        self.assertContains(page, "Mark this email verified")
        self.assertContains(page, "Verification required")

        response = self.action()
        self.assertRedirects(response, reverse("founder:account_detail", args=[self.student.pk]),
                             fetch_redirect_response=False)
        self.student.refresh_from_db()
        self.assertTrue(self.student.is_verified)
        entry = AuditLog.objects.filter(action="FOUNDER_ACCOUNT_EMAIL_VERIFIED").latest("pk")
        self.assertEqual(entry.user, self.owner)
        self.assertIn(f"#{self.student.pk}", entry.description)
        self.assertNotIn(self.student.email, entry.description)
        # The offer disappears once it has been used.
        self.assertNotContains(self.client.get(reverse("founder:account_detail", args=[self.student.pk])),
                               "Mark this email verified")

    def test_an_already_verified_account_is_left_alone(self):
        self.assertEqual(self.unlock().status_code, 302)
        self.assertTrue(self.action().status_code == 302)
        audits = AuditLog.objects.filter(action="FOUNDER_ACCOUNT_EMAIL_VERIFIED").count()
        self.action()
        self.student.refresh_from_db()
        self.assertTrue(self.student.is_verified)
        self.assertEqual(AuditLog.objects.filter(action="FOUNDER_ACCOUNT_EMAIL_VERIFIED").count(), audits)

    def test_the_action_requires_founder_authority_and_step_up(self):
        self.client.force_login(self.actor)
        self.assertEqual(self.action().status_code, 403)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_verified)

        self.client.force_login(self.owner)
        locked = self.action()
        self.assertRedirects(locked, reverse("founder:verify"), fetch_redirect_response=False)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_verified)

    def test_the_action_is_a_post_only_route(self):
        self.assertEqual(self.unlock().status_code, 302)
        self.assertEqual(self.client.get(reverse("founder:account_verify", args=[self.student.pk])).status_code, 405)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_verified)
