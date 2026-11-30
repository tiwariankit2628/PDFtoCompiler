"""Long titles must not break cards or widen the page on a phone.

The dashboards list exam titles next to a button. Before this guard the title
could not shrink, so it ran under the button and pushed it out of the card, and
the whole card overflowed on a narrow screen.
"""
from decimal import Decimal
from html.parser import HTMLParser

from django.test import TestCase, override_settings
from django.utils.html import escape
from django.urls import reverse

from apps.accounts.models import User
from apps.exams.models import Category, Exam, ExamAttempt

LONG_TITLE = ("The Living World & Biological Classification (Taxonomy, Binomial "
              "Nomenclature and the Five Kingdom System) — Revision Paper 2027")

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}


class _Balance(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.problems = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack:
            self.problems.append(f"stray </{tag}>")
        elif self.stack[-1] != tag:
            self.problems.append(f"</{tag}> closes <{self.stack[-1]}>")
            self.stack.pop()
        else:
            self.stack.pop()


def unbalanced_tags(html):
    parser = _Balance()
    parser.feed(html)
    return parser.problems + [f"unclosed <{tag}>" for tag in parser.stack]


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DashboardLongTitleTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name="Layout fixtures", slug="layout-fixtures")
        self.student = User.objects.create_user("layout-student", email="ls@example.test",
                                               role="STUDENT", exam_track="neet")
        self.teacher = User.objects.create_user("layout-teacher", email="lt@example.test",
                                               role="TEACHER")
        self.exam = Exam.objects.create(
            slug="layout-long-title", title=LONG_TITLE, category=self.category,
            creator=self.teacher, status=Exam.ExamStatus.PUBLISHED, subject="Biology",
            target_exam="NEET", target_type="neet", duration_minutes=180,
            total_marks=Decimal("4.00"), passing_percentage=Decimal("40.00"),
            show_result_immediately=True, description="Long title fixture")
        self.attempt = ExamAttempt.objects.create(exam=self.exam, student=self.student)

    def test_student_attempt_rows_use_the_shrinking_row(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("core:student_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(escape(LONG_TITLE), body)
        self.assertIn("list-row__main", body)
        self.assertIn("list-row__action", body)
        self.assertIn("clamp-2", body)
        self.assertEqual(unbalanced_tags(body), [])

    def test_teacher_dashboard_rows_use_the_shrinking_row(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("core:teacher_dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("list-row__main", body)
        self.assertEqual(unbalanced_tags(body), [])

    def test_the_css_keeps_the_safety_rules(self):
        from pathlib import Path
        from django.conf import settings
        sheet = Path(settings.BASE_DIR, "static", "css", "style.css").read_text()
        self.assertIn(".row > * { min-width: 0; }", sheet)
        self.assertIn(".list-row__main { flex: 1 1 auto; min-width: 0; }", sheet)
        self.assertIn(".clamp-2", sheet)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PageMarkupTests(TestCase):
    """Pages touched by the layout fix must still render as valid, balanced HTML."""

    def setUp(self):
        self.student = User.objects.create_user("markup-student", email="ms@example.test",
                                                role="STUDENT", exam_track="jee")

    def assert_balanced(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertEqual(unbalanced_tags(response.content.decode()), [], url)
        return response

    def test_student_pages_are_balanced(self):
        self.client.force_login(self.student)
        for url in (reverse("core:student_dashboard"), reverse("exams:exam_catalog"),
                    reverse("exams:series"), reverse("questions:practice_list"),
                    reverse("payments:plans"), reverse("library:index"),
                    reverse("exams:classroom_join")):
            self.assert_balanced(url)

    def test_public_pages_are_balanced(self):
        self.client.logout()
        for url in (reverse("core:home"), reverse("public_series")):
            self.assert_balanced(url)
