"""Every template must compile, and every upload screen must warn about the wait."""
from pathlib import Path

from django.conf import settings
from django.template import TemplateSyntaxError
from django.template.loader import get_template
from django.test import SimpleTestCase


class TemplateCompileTests(SimpleTestCase):
    def test_every_template_compiles(self):
        """`manage.py check` does not build templates; a stray endblock ships a 500."""
        root = Path(settings.BASE_DIR) / "templates"
        broken = []
        for path in sorted(root.rglob("*.html")):
            relative = path.relative_to(root).as_posix()
            try:
                get_template(relative)
            except TemplateSyntaxError as exc:
                broken.append(f"{relative}: {exc}")
        self.assertEqual(broken, [], "Template syntax errors:\n" + "\n".join(broken))

    def test_upload_screens_show_the_extraction_wait_screen(self):
        """A 2-5 minute extraction must never look frozen."""
        for name in ("base.html", "founder/base.html"):
            with self.subTest(template=name):
                source = (Path(settings.BASE_DIR) / "templates" / name).read_text(encoding="utf-8")
                self.assertIn("js/upload-progress.js", source)

    def test_forms_that_upload_a_pdf_are_marked_for_the_wait_screen(self):
        root = Path(settings.BASE_DIR) / "templates"
        for name in ("founder/pdf_upload.html", "founder/admin_slot_pdf_upload.html",
                     "questions/practice_upload.html", "questions/paper_upload.html"):
            with self.subTest(template=name):
                source = (root / name).read_text(encoding="utf-8")
                self.assertIn('data-extracting="true"', source)
