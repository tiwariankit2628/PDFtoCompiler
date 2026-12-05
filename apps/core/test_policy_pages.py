"""The public legal pages, and the crash they used to cause for staff."""
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User


class PolicyPageTests(TestCase):
    """Payment providers review these pages before a live account is approved."""

    def test_pages_are_public_and_render(self):
        for name in ("core:terms", "core:privacy", "core:refund_policy"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "{%")
                self.assertNotContains(response, "{{")

    def test_terms_name_the_seller(self):
        response = self.client.get(reverse("core:terms"))
        self.assertContains(response, "Terms")
        # The seller is named from POLICY_*, so a reviewer can match it to KYC.
        self.assertContains(response, 'mailto:')

    @override_settings(POLICY_ENTITY_NAME="Example Study Circle",
                       POLICY_JURISDICTION="Ludhiana, Punjab",
                       POLICY_GSTIN="22AAAAA0000A1Z5")
    def test_settings_drive_the_wording(self):
        response = self.client.get(reverse("core:terms"))
        self.assertContains(response, "Example Study Circle")
        self.assertContains(response, "Ludhiana, Punjab")
        self.assertContains(response, "22AAAAA0000A1Z5")

    @override_settings(POLICY_REFUND_WINDOW_DAYS=3)
    def test_refund_window_comes_from_settings(self):
        response = self.client.get(reverse("core:refund_policy"))
        self.assertContains(response, "3 days")

    def test_refund_page_states_what_is_not_refundable(self):
        response = self.client.get(reverse("core:refund_policy"))
        self.assertContains(response, "opened")
        self.assertContains(response, "Razorpay")

    def test_footer_links_to_every_policy(self):
        response = self.client.get(reverse("core:home"))
        for name in ("core:terms", "core:privacy", "core:refund_policy"):
            with self.subTest(link=name):
                self.assertContains(response, f'href="{reverse(name)}"')

    def test_policies_link_to_each_other(self):
        terms = self.client.get(reverse("core:terms"))
        self.assertContains(terms, reverse("core:refund_policy"))
        self.assertContains(terms, reverse("core:privacy"))


class StaffPageWithoutDjangoAdminTests(TestCase):
    """A staff account must still browse the site when admin urls are off.

    The old navbar reversed "admin:index" unconditionally for staff, and with
    ENABLE_DJANGO_ADMIN=False that namespace does not exist, so every public
    page raised NoReverseMatch and answered 500.
    """

    def setUp(self):
        self.staff = User.objects.create_user(
            username="staffer", email="staffer@example.com", password="Str0ng-Pass-9x!",
            is_staff=True, is_superuser=True, is_verified=True,
        )

    @override_settings(ENABLE_DJANGO_ADMIN=False)
    def test_home_renders_for_staff(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Django Admin")

    @override_settings(ENABLE_DJANGO_ADMIN=False)
    def test_legal_pages_render_for_staff(self):
        self.client.force_login(self.staff)
        for name in ("core:terms", "core:privacy", "core:refund_policy"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    @override_settings(ENABLE_DJANGO_ADMIN=True, DJANGO_ADMIN_PATH="internal-admin")
    def test_admin_link_appears_only_when_admin_is_served(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "/internal-admin/")
