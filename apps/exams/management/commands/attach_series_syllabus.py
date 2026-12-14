"""Attach a series' syllabus PDF from the command line.

The founder console does this with a file chooser; this command exists for the
case where the PDF already sits on the server (a fresh deploy, a new AITS
booklet) and nobody wants to open a browser to add it.

    python manage.py attach_series_syllabus --series 4 --file docs/aits.pdf
    python manage.py attach_series_syllabus --list
"""
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError

from apps.exams.models import TestSeries
from apps.exams.syllabus import attach_syllabus, clear_syllabus


class Command(BaseCommand):
    help = "Attach, replace or clear the one syllabus PDF of a test series."

    def add_arguments(self, parser):
        parser.add_argument("--series", type=int, help="TestSeries id.")
        parser.add_argument("--file", help="Path to the syllabus PDF.")
        parser.add_argument("--clear", action="store_true", help="Remove the attached syllabus.")
        parser.add_argument("--list", action="store_true", help="Show every series and its syllabus.")

    def handle(self, *args, **options):
        if options["list"]:
            rows = TestSeries.objects.order_by("track", "title", "pk")
            if not rows:
                self.stdout.write("No series exist yet.")
            for series in rows:
                state = (f"{series.syllabus_pages}p · {series.syllabus_size_label}"
                         if series.has_syllabus else "—")
                self.stdout.write(f"#{series.pk:<4} {series.track:<5} {state:<12} {series.title}")
            return

        if not options["series"]:
            raise CommandError("Pass --series <id> with --file, or use --list.")
        series = TestSeries.objects.filter(pk=options["series"]).first()
        if not series:
            raise CommandError(f"No series with id {options['series']}.")

        if options["clear"]:
            removed = clear_syllabus(series)
            self.stdout.write(self.style.SUCCESS(
                "Syllabus removed." if removed else "There was no syllabus to remove."))
            return

        if not options["file"]:
            raise CommandError("Pass --file <path to a PDF>.")
        path = Path(options["file"]).expanduser()
        if not path.is_file():
            raise CommandError(f"{path} does not exist.")
        with path.open("rb") as handle:
            attach_syllabus(series, File(handle, name=path.name))
        self.stdout.write(self.style.SUCCESS(
            f"Attached {series.syllabus_pages}-page syllabus "
            f"({series.syllabus_size_label}) to #{series.pk} {series.title}."))
