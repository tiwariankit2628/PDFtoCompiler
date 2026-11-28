"""Complimentary series access: given by support, never written as money."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret
from apps.core.models import AuditLog, FounderAccess
from apps.exams.models import Category, Exam, ExamAttempt, TestSeries
from apps.payments.models import CreditGrant, PackCheckout, PackPayment, SeriesAccess
from apps.payments.packs import has_series_access

TEST_KEY = Fernet.generate_key().decode()
TEST_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticFounderPassword987!"


@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=TEST_KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ComplimentarySeriesAccessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("access-owner", "access-owner@example.test", PASSWORD)
        self.student = User.objects.create_user("access-student", "access-student@example.test", PASSWORD,
                                                role="STUDENT", exam_track="jee")
        self.other = User.objects.create_user("access-other", "access-other@example.test", PASSWORD,
                                              role="STUDENT", exam_track="jee")
        self.teacher = User.objects.create_user("access-teacher", "access-teacher@example.test", PASSWORD,
                                                role="TEACHER")
        self.category = Category.objects.create(name="Access", slug="access-category")
        self.series = TestSeries.objects.create(track="jee", title="JEE Main Series", price_paise=29900,
                                                expected_tests=16, free_test_count=1, is_active=True)
        FounderAccess.objects.create(user=self.owner, is_enabled=True,
                                     encrypted_totp_secret=encrypt_secret(TEST_SECRET))

    # -- helpers ------------------------------------------------------------
    def unlock(self):
        self.client.force_login(self.owner)
        code = pyotp.TOTP(TEST_SECRET).at(int(timezone.now().timestamp()))
        with patch("apps.core.founder_security.timezone.now", return_value=timezone.now()):
            return self.client.post(reverse("founder:verify"), {"password": PASSWORD, "code": code})

    def grant_from_account(self, **overrides):
        data = {"action": "grant", "series": self.series.pk, "duration": "365",
                "reason": "scholarship", "note": "Synthetic scholarship"}
        data.update(overrides)
        return self.client.post(reverse("founder:account_series_access", args=[self.student.pk]), data)

    def grant_from_series(self, **overrides):
        data = {"action": "grant", "student": self.student.email, "duration": "lifetime",
                "reason": "support", "note": ""}
        data.update(overrides)
        return self.client.post(reverse("founder:series_access", args=[self.series.pk]), data)

    def messages_text(self, response):
        return " ".join(str(message) for message in response.wsgi_request._messages)

    # -- grant --------------------------------------------------------------
    def test_support_can_open_a_paid_series_for_one_student_without_a_payment(self):
        self.assertEqual(self.unlock().status_code, 302)
        self.assertFalse(has_series_access(self.student, self.series))
        response = self.grant_from_account()
        self.assertRedirects(response, reverse("founder:account_detail", args=[self.student.pk]),
                             fetch_redirect_response=False)

        access = SeriesAccess.objects.get()
        self.assertEqual(access.user, self.student)
        self.assertEqual(access.series, self.series)
        self.assertEqual(access.granted_by, self.owner)
        self.assertEqual(access.reason, "scholarship")
        self.assertEqual(access.note, "Synthetic scholarship")
        self.assertIsNotNone(access.expires_at)
        self.assertTrue(access.is_active)

        self.assertTrue(has_series_access(self.student, self.series))
        self.assertFalse(has_series_access(self.other, self.series))
        # No money was invented: no checkout, payment or credit grant exists.
        self.assertFalse(PackCheckout.objects.exists())
        self.assertFalse(PackPayment.objects.exists())
        self.assertFalse(CreditGrant.objects.exists())
        entry = AuditLog.objects.filter(action="FOUNDER_SERIES_ACCESS_GRANTED").latest("pk")
        self.assertIn(f"account #{self.student.pk}", entry.description)
        self.assertIn(f"Series #{self.series.pk}", entry.description)
        self.assertNotIn(self.student.email, entry.description)

        # The student sees an honest label, not a fake purchase.
        self.client.force_login(self.student)
        page = self.client.get(reverse("exams:series_detail", args=[self.series.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Series unlocked")
        self.assertContains(page, "provided by PARIKSHARA support")

    def test_the_same_grant_is_never_duplicated(self):
        self.unlock()
        self.grant_from_account()
        second = self.grant_from_account()
        self.assertRedirects(second, reverse("founder:account_detail", args=[self.student.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(SeriesAccess.objects.count(), 1)
        self.assertIn("already has complimentary access", self.messages_text(second))

    def test_a_series_page_can_give_access_by_username_email_or_number(self):
        self.unlock()
        for value in (self.student.email, self.student.username.upper(), str(self.student.pk)):
            with self.subTest(value=value):
                SeriesAccess.objects.all().delete()
                response = self.grant_from_series(student=value)
                self.assertRedirects(response, reverse("founder:series_detail", args=[self.series.pk]),
                                     fetch_redirect_response=False)
                self.assertEqual(SeriesAccess.objects.count(), 1, value)

    def test_an_unknown_or_ambiguous_student_is_refused(self):
        self.unlock()
        for value in ("nobody-here", "", "not an email", "x" * 200):
            with self.subTest(value=value):
                self.grant_from_series(student=value)
                self.assertFalse(SeriesAccess.objects.exists())
        # A number that is also somebody's username cannot be guessed.
        User.objects.create_user(str(self.student.pk), "collide@example.test", PASSWORD,
                                 role="STUDENT", exam_track="jee")
        response = self.grant_from_series(student=str(self.student.pk))
        self.assertIn("More than one account matches", self.messages_text(response))
        self.assertFalse(SeriesAccess.objects.exists())

    def test_only_students_can_receive_series_access(self):
        self.unlock()
        response = self.grant_from_series(student=self.teacher.email)
        self.assertIn("only be given to a student", self.messages_text(response))
        self.assertFalse(SeriesAccess.objects.exists())

    def test_an_invalid_reason_or_duration_writes_nothing(self):
        self.unlock()
        self.grant_from_account(reason="because")
        self.assertFalse(SeriesAccess.objects.exists())
        self.grant_from_account(duration="0")
        self.assertFalse(SeriesAccess.objects.exists())
        self.grant_from_account(duration="forever")
        self.assertFalse(SeriesAccess.objects.exists())
        # A missing series choice is refused too.
        self.client.post(reverse("founder:account_series_access", args=[self.student.pk]),
                         {"action": "grant", "duration": "365", "reason": "support"})
        self.assertFalse(SeriesAccess.objects.exists())

    # -- revoke and expiry --------------------------------------------------
    def test_revoking_removes_access_but_keeps_attempts_and_results(self):
        self.unlock()
        self.grant_from_account()
        access = SeriesAccess.objects.get()
        exam = Exam.objects.create(title="Preserved attempt", slug="preserved-attempt", category=self.category,
                                   creator=self.owner, status=Exam.ExamStatus.PUBLISHED, is_free=False)
        attempt = ExamAttempt.objects.create(exam=exam, student=self.student,
                                             expires_at=timezone.now() + timedelta(minutes=30),
                                             status=ExamAttempt.AttemptStatus.IN_PROGRESS)

        response = self.client.post(reverse("founder:account_series_access", args=[self.student.pk]),
                                    {"action": "revoke", "access": access.pk, "note": "Chargeback"})
        self.assertRedirects(response, reverse("founder:account_detail", args=[self.student.pk]),
                             fetch_redirect_response=False)
        access.refresh_from_db()
        self.assertIsNotNone(access.revoked_at)
        self.assertEqual(access.revoked_by, self.owner)
        self.assertEqual(access.revoke_note, "Chargeback")
        self.assertFalse(has_series_access(self.student, self.series))
        self.assertTrue(ExamAttempt.objects.filter(pk=attempt.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="FOUNDER_SERIES_ACCESS_REVOKED").exists())
        # A revoked row cannot be revoked twice.
        self.client.post(reverse("founder:account_series_access", args=[self.student.pk]),
                         {"action": "revoke", "access": access.pk})
        self.assertEqual(SeriesAccess.objects.count(), 1)

    def test_an_expired_grant_stops_unlocking(self):
        self.unlock()
        self.grant_from_account()
        SeriesAccess.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertFalse(has_series_access(self.student, self.series))
        # An expired grant does not block a fresh one.
        self.grant_from_account()
        self.assertEqual(SeriesAccess.objects.count(), 2)
        self.assertTrue(has_series_access(self.student, self.series))

    def test_one_account_cannot_revoke_another_accounts_grant(self):
        self.unlock()
        self.grant_from_account()
        access = SeriesAccess.objects.get()
        response = self.client.post(reverse("founder:account_series_access", args=[self.other.pk]),
                                    {"action": "revoke", "access": access.pk})
        self.assertEqual(response.status_code, 404)
        access.refresh_from_db()
        self.assertIsNone(access.revoked_at)

    # -- permissions --------------------------------------------------------
    def test_access_cannot_be_given_without_founder_authority_and_step_up(self):
        self.client.force_login(self.student)
        self.assertEqual(self.grant_from_account().status_code, 403)
        self.assertFalse(SeriesAccess.objects.exists())

        self.client.force_login(self.owner)  # enrolled but not unlocked in this session
        locked = self.grant_from_account()
        self.assertRedirects(locked, reverse("founder:verify"), fetch_redirect_response=False)
        self.assertFalse(SeriesAccess.objects.exists())

    def test_the_route_is_post_only(self):
        self.unlock()
        self.assertEqual(self.client.get(reverse("founder:account_series_access",
                                                 args=[self.student.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse("founder:series_access",
                                                 args=[self.series.pk])).status_code, 405)

    def test_the_series_page_shows_the_panel_and_the_granted_students(self):
        self.unlock()
        page = self.client.get(reverse("founder:series_detail", args=[self.series.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "COMPLIMENTARY ACCESS")
        self.assertContains(page, "Give free access")
        self.assertContains(page, "Nobody has complimentary access to this series.")
        self.grant_from_account()
        page = self.client.get(reverse("founder:series_detail", args=[self.series.pk]))
        self.assertContains(page, self.student.username)
        self.assertContains(page, "Scholarship")
        self.assertContains(page, "Active")

    def test_the_grant_panel_is_only_offered_for_students(self):
        self.unlock()
        page = self.client.get(reverse("founder:account_detail", args=[self.student.pk]))
        self.assertContains(page, "Give free access")
        self.assertContains(page, "COMPLIMENTARY SERIES ACCESS")
        teacher_page = self.client.get(reverse("founder:account_detail", args=[self.teacher.pk]))
        self.assertNotContains(teacher_page, "COMPLIMENTARY SERIES ACCESS")
