"""Error pages must explain without leaking, and must work without the database.

A 500 is often a database outage; an error page that queries the database turns
a small failure into a blank browser. These tests pin both halves.
"""
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from apps.core import views


class NotFoundTests(TestCase):
    @override_settings(DEBUG=False)
    def test_an_unknown_url_gets_the_branded_page(self):
        response = self.client.get("/this-page-does-not-exist/")
        self.assertEqual(response.status_code, 404)
        body = response.content.decode()
        self.assertIn("could not find that page", body)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertIn("noindex", response["X-Robots-Tag"])


class ErrorPageTests(SimpleTestCase):
    def test_the_500_page_renders_without_a_database(self):
        request = RequestFactory().get("/")
        # No database access inside the view: SimpleTestCase forbids it.
        response = views.error_500(request)
        self.assertEqual(response.status_code, 500)
        body = response.content.decode()
        self.assertIn("Something broke on our side", body)
        for leak in ("Traceback", "Exception", "/home/", "/srv/", "sqlite", "SELECT"):
            self.assertNotIn(leak, body)

    def test_403_and_400_are_served_with_their_own_copy(self):
        request = RequestFactory().get("/")
        self.assertIn("not allowed", views.error_403(request).content.decode())
        self.assertIn("could not be understood", views.error_400(request).content.decode())


class LoggingPolicyTests(SimpleTestCase):
    def test_sql_parameters_are_not_written_to_the_log(self):
        from django.conf import settings

        # DEBUG=True would otherwise print every SQL statement with its values.
        self.assertEqual(settings.LOGGING["loggers"]["django.db.backends"]["level"], "WARNING")
        self.assertEqual(settings.LOGGING["loggers"]["django.db.backends"]["handlers"], [])
