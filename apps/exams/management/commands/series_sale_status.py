"""Explain why the paid series are, or are not, on sale."""
from django.core.management.base import BaseCommand

from apps.exams.models import TestSeries
from apps.exams.series_diagnostics import explain_series, slot_report


class Command(BaseCommand):
    help = "Show every series with its sale state and the exact reason a paid series is not on sale."

    def add_arguments(self, parser):
        parser.add_argument("--id", type=int, help="One series only")
        parser.add_argument("--track", help="jee or neet")

    def handle(self, *args, **options):
        series = TestSeries.objects.order_by("track", "title")
        if options["id"]:
            series = series.filter(pk=options["id"])
        if options["track"]:
            series = series.filter(track=options["track"].lower())
        rows = list(series)
        if not rows:
            self.stdout.write("No series match. Create one from Founder -> Series.")
            return
        for item in rows:
            report = explain_series(item)
            self.stdout.write("")
            self.stdout.write(f"{item.title}  [{item.track.upper()} · {item.get_release_mode_display()}]")
            self.stdout.write(f"  price        : Rs {item.price_rupees}" if item.price_paise
                              else "  price        : free")
            self.stdout.write(f"  active       : {'yes' if item.is_active else 'no (draft)'}")
            self.stdout.write(f"  free tests   : {item.free_test_count} of {item.expected_tests}")
            self.stdout.write(f"  ON SALE      : {'yes' if report['on_sale'] else 'no'}")
            for row in (slot_report(slot) for slot in report["slots"]):
                slot = row["slot"]
                if not slot.exam_id:
                    kind = "free" if slot.position <= item.free_test_count else "paid"
                    self.stdout.write(f"    slot {slot.position:>2} ({kind}) : empty")
                    continue
                state = "ready" if row["ready"] else "blocked"
                self.stdout.write(f"    slot {slot.position:>2} "
                                  f"({'free' if row['free'] else 'paid'}) : {state}")
                for problem in row["problems"][:6]:
                    self.stdout.write(f"        - {problem}")
            if report["blockers"]:
                self.stdout.write("  students cannot buy because")
                for blocker in report["blockers"]:
                    self.stdout.write(f"    - {blocker}")
                self.stdout.write("  fix: open Founder -> Series -> this series, publish the test "
                                  "through the PDF upload + review step")
                self.stdout.write("       (that step creates the private copy a paid series needs), "
                                  "then re-run this command")
        self.stdout.write("")
