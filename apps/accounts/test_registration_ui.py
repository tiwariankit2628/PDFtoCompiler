"""Tests for the redesigned auth + role-aware public registration.

Covers Student/Teacher registration, server-side role validation, dashboard
routing, unauthorized access, and the requested navigation/dashboard removals.
"""
import re
from urllib.parse import urlsplit

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.exams.models import Category
from .models import User


BASE = {
    "first_name": "Sam", "last_name": "Lee",
    "email": "sam@example.com", "password": "StrongPass99!",
    "confirm_password": "StrongPass99!",
}


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   PUBLIC_BASE_URL="https://register.example.test")
class PublicRegistrationTests(TestCase):
    def _verify_and_route(self, response, expected_dashboard):
        self.assertRedirects(response, reverse("accounts:verification_pending"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse("core:dashboard_router")),
                             reverse("accounts:verification_pending"), fetch_redirect_response=False)
        url = re.search(r"https://register\.example\.test/\S+", mail.outbox[-1].body).group(0)
        self.client.post(urlsplit(url).path)
        self.assertRedirects(self.client.get(reverse("core:dashboard_router")), expected_dashboard)

    def _post(self, **extra):
        data = dict(BASE)
        data.update(extra)
        return self.client.post(reverse("accounts:register"), data)

    def test_role_link_only_preselects_the_two_public_roles(self):
        for requested, expected in (("teacher", "TEACHER"), ("STUDENT", "STUDENT"), ("ADMIN", "STUDENT"), ("", "STUDENT")):
            with self.subTest(requested=requested):
                response = self.client.get(reverse("accounts:register"), {"role": requested})
                self.assertEqual(response.context["form"]["role"].value(), expected)
                self.assertContains(response, f'value="{expected}" checked')

    def test_student_registration_creates_student_and_routes(self):
        resp = self._post(username="stud1", email="s1@example.com", role="STUDENT", target_exam="JEE")
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="stud1")
        self.assertEqual(user.role, User.Roles.STUDENT)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        # Logged in, but dashboard access requires genuine signed-link verification.
        self.assertTrue(user.verification_required)
        self.assertFalse(user.is_verified)
        self._verify_and_route(resp, reverse("core:student_dashboard"))

    def test_teacher_registration_creates_unprivileged_teacher(self):
        resp = self._post(username="teach1", email="t1@example.com", role="TEACHER")
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="teach1")
        self.assertEqual(user.role, User.Roles.TEACHER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        # No categories granted by self-registration.
        self.assertEqual(user.assigned_categories.count(), 0)
        self.assertTrue(user.verification_required)
        self.assertFalse(user.is_verified)
        self._verify_and_route(resp, reverse("core:teacher_dashboard"))

    def test_missing_role_defaults_to_student_legacy_client(self):
        # A missing role defaults to student, which still requires an exam.
        resp = self._post(username="legacy1", email="l1@example.com", target_exam="NEET")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(User.objects.get(username="legacy1").role, User.Roles.STUDENT)

    def test_cannot_self_register_as_admin(self):
        resp = self._post(username="evil1", email="e1@example.com", role="ADMIN")
        # Form is rejected (invalid choice); no account is created.
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="evil1").exists())

    def test_cannot_self_register_as_superuser_role(self):
        resp = self._post(username="evil2", email="e2@example.com", role="SUPER_ADMIN")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="evil2").exists())

    def test_cannot_inject_staff_or_superuser_flags(self):
        # Even if a crafted POST includes elevated flags, they are ignored.
        resp = self._post(username="inject1", email="i1@example.com", role="TEACHER",
                          is_staff="on", is_superuser="true")
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="inject1")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)


class DashboardRoutingAndAccessTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            username="s_user", email="s_user@ex.com", password="Password123!", role=User.Roles.STUDENT, exam_track="jee")
        self.teacher = User.objects.create_user(
            username="t_user", email="t_user@ex.com", password="Password123!", role=User.Roles.TEACHER)

    def test_router_sends_student_and_teacher_correctly(self):
        self.client.login(username="s_user", password="Password123!")
        r = self.client.get(reverse("core:dashboard_router"))
        self.assertRedirects(r, reverse("core:student_dashboard"))
        self.client.logout()
        self.client.login(username="t_user", password="Password123!")
        r = self.client.get(reverse("core:dashboard_router"))
        self.assertRedirects(r, reverse("core:teacher_dashboard"))

    def test_student_cannot_access_teacher_area(self):
        self.client.login(username="s_user", password="Password123!")
        self.assertEqual(self.client.get(reverse("questions:paper_upload")).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:teacher_dashboard")).status_code, 403)

    def test_teacher_cannot_access_student_dashboard(self):
        self.client.login(username="t_user", password="Password123!")
        self.assertEqual(self.client.get(reverse("core:student_dashboard")).status_code, 403)

    def test_anonymous_redirected_to_login(self):
        r = self.client.get(reverse("core:student_dashboard"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("accounts:login"), r.url)

    def test_self_registered_teacher_sees_pending_access_guidance(self):
        self.client.login(username="t_user", password="Password123!")
        html = self.client.get(reverse("core:teacher_dashboard")).content.decode()
        self.assertIn("awaiting category access", html)

    def test_teacher_with_category_has_no_pending_banner(self):
        cat = Category.objects.create(name="Physics", slug="physics", is_active=True)
        self.teacher.assigned_categories.add(cat)
        self.client.login(username="t_user", password="Password123!")
        html = self.client.get(reverse("core:teacher_dashboard")).content.decode()
        self.assertNotIn("awaiting category access", html)


class NavigationAndSectionRemovalTests(TestCase):
    def test_removed_nav_links_absent_on_home(self):
        html = self.client.get(reverse("core:home")).content.decode()
        self.assertNotIn("Exam Categories", html)   # nav link removed
        self.assertNotIn("Architecture", html)      # nav + footer link removed
        self.assertIn("Contact", html)              # useful nav kept

    def test_removed_student_dashboard_sections_absent(self):
        user = User.objects.create_user(
            username="s_sec", email="s_sec@ex.com", password="Password123!", role=User.Roles.STUDENT, exam_track="jee")
        self.client.login(username="s_sec", password="Password123!")
        html = self.client.get(reverse("core:student_dashboard")).content.decode()
        self.assertNotIn("Available Online Examinations", html)
        self.assertNotIn("Explore Examination Categories", html)

    def test_register_page_offers_both_roles(self):
        html = self.client.get(reverse("accounts:register")).content.decode()
        self.assertIn('value="STUDENT"', html)
        self.assertIn('value="TEACHER"', html)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   PUBLIC_BASE_URL="https://register.example.test")
class ExistingAccountRegistrationTests(TestCase):
    """A returning visitor must never hit a dead end.

    Registering with an email that already exists used to say only "An account
    with this email already exists" (plus a second "username is taken" when the
    browser had filled the username field with the email). The account was real
    and visible in the admin, so to the user the form looked broken.
    """

    def post(self, **overrides):
        data = {"first_name": "Ananya", "last_name": "Gupta",
                "username": "ananya76gupta@gmail.com", "email": "ananya76gupta@gmail.com",
                "target_exam": "NEET", "role": "STUDENT",
                "password": "StrongPass99!", "confirm_password": "StrongPass99!"}
        data.update(overrides)
        return self.client.post(reverse("accounts:register"), data)

    def make_user(self, **kwargs):
        defaults = dict(username="old-name", email="ananya76gupta@gmail.com",
                        password="StrongPass99!", role=User.Roles.STUDENT,
                        exam_track="neet", is_verified=True)
        defaults.update(kwargs)
        return User.objects.create_user(**defaults)

    def test_a_verified_account_is_pointed_at_sign_in(self):
        self.make_user()
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].existing_account)
        self.assertContains(response, "An account with this email already exists")
        self.assertContains(response, "Sign in to this account")
        self.assertEqual(User.objects.filter(email="ananya76gupta@gmail.com").count(), 1)

    def test_an_unverified_account_is_told_to_finish_verifying(self):
        self.make_user(is_verified=False, verification_required=True)
        response = self.post()
        self.assertContains(response, "not verified yet")
        self.assertContains(response, "Sign in to this account")

    def test_a_google_only_account_is_pointed_at_google_sign_in(self):
        User.objects.create_user(username="google_" + "a" * 32, email="ananya76gupta@gmail.com",
                                 password=None, role=User.Roles.STUDENT, exam_track="neet")
        response = self.post()
        self.assertContains(response, "account created with Google")
        self.assertContains(response, "Continue with Google")

    def test_the_username_noise_is_dropped_when_the_email_is_the_collision(self):
        self.make_user()
        response = self.post()
        form = response.context["form"]
        self.assertNotIn("username", form.errors)
        self.assertIn("email", form.errors)

    def test_a_separate_username_collision_still_explains_itself(self):
        self.make_user(username="taken_name", email="someone-else@example.com")
        response = self.post(username="taken_name")
        self.assertContains(response, "This username is already taken")
        self.assertContains(response, "not your email address")

    def test_the_form_cannot_be_submitted_twice_by_a_double_tap(self):
        html = self.client.get(reverse("accounts:register")).content.decode()
        self.assertIn("data-single-submit", html)
        self.assertIn("data-submit-button", html)
        self.assertIn("Creating your account", html)

    def test_a_successful_registration_still_reaches_the_verification_page(self):
        response = self.post()
        self.assertRedirects(response, reverse("accounts:verification_pending"),
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("accounts:verification_pending")).status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
