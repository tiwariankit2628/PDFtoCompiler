"""Public, login-free pages for the paid test series.

A student who lands from a WhatsApp forward must be able to see what the series
contains before signing up, and the page must never expose anything private: no
question text, no answer keys, no source PDF, no candidate data. Only counts,
titles of already-published tests, the price and the free-test promise.
"""
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.generic import TemplateView

from apps.core.seo import breadcrumb_schema, item_list_schema

from apps.library.models import LibraryChapter
from apps.payments.packs import has_complimentary_access, has_series_access

from .models import Exam, TestSeries
from .series import series_on_sale, slot_is_free, slot_ready


def _published_rows(series):
    """Only the tests a candidate can actually open today."""
    slots = (series.slots.select_related("exam")
             .filter(exam__isnull=False).order_by("position"))
    ready = [slot for slot in slots if slot_ready(slot)]
    counts = {row["id"]: row["total"] for row in
              Exam.objects.filter(pk__in=[slot.exam_id for slot in ready])
              .annotate(total=Count("exam_questions")).values("id", "total")}
    return [{
        "slot": slot,
        "exam": slot.exam,
        "free": slot_is_free(slot),
        "questions": counts.get(slot.exam_id, 0),
    } for slot in ready]


def live_series_cards(track):
    """Series a visitor can open today, with the count of papers that are ready.

    The landing pages for "neet mock test" and "jee main mock test" need this too,
    and they must never advertise a paper that is still being built.
    """
    cards = []
    for series in (TestSeries.objects.filter(is_active=True, track=track)
                   .order_by("title")):
        rows = _published_rows(series)
        if rows:
            cards.append({"series": series, "tests": len(rows)})
    return cards


def _library_stats(track):
    """The page-wise library is part of the offer; say so only if it exists."""
    chapters = LibraryChapter.objects.filter(track=track, is_active=True)
    pages = chapters.aggregate(total=Count("pages"))["total"] or 0
    return {"chapters": chapters.count(), "pages": pages}


class PublicSeriesCatalogView(TemplateView):
    """Every active series that has at least one ready test."""

    template_name = "exams/public_series_catalog.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        cards = []
        for series in TestSeries.objects.filter(is_active=True).order_by("track", "title", "pk"):
            rows = _published_rows(series)
            if not rows:
                continue  # never advertise an empty shell
            cards.append({
                "series": series,
                "tests": len(rows),
                "questions": sum(row["questions"] for row in rows),
                "minutes": sum(row["exam"].duration_minutes for row in rows),
                "free_tests": sum(1 for row in rows if row["free"]),
                "on_sale": series_on_sale(series),
                "library": _library_stats(series.track),
            })
        context["cards"] = cards
        # Structured data for the catalogue and the trail back home.
        context["item_list_json"] = item_list_schema(cards) if cards else ""
        context["breadcrumb_json"] = breadcrumb_schema(
            [("Home", "/"), ("Test series", reverse("public_series"))])
        return context


class PublicSeriesDetailView(TemplateView):
    """One series: its published tests, what is included, and the price."""

    template_name = "exams/public_series_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        series = get_object_or_404(TestSeries, pk=kwargs["pk"], is_active=True)
        rows = _published_rows(series)
        if not rows:
            # Never advertise a shell: an empty or unfinished series is a 404.
            raise Http404("That series is not open yet.")
        context.update({
            "series": series,
            "rows": rows,
            "tests": len(rows),
            "questions": sum(row["questions"] for row in rows),
            "minutes": sum(row["exam"].duration_minutes for row in rows),
            "free_tests": sum(1 for row in rows if row["free"]),
            "on_sale": series_on_sale(series),
            "library": _library_stats(series.track),
            "first_free": next((row for row in rows if row["free"]), None),
            "signed_in": self.request.user.is_authenticated,
            "is_student": bool(getattr(self.request.user, "is_student", False)),
        })
        # Search engines read this instead of guessing from the layout.
        from apps.core.seo import series_schema
        context["schema_json"] = series_schema(
            self.request, series,
            tests=len(rows), questions=context["questions"],
            free_tests=context["free_tests"])
        context["breadcrumb_json"] = breadcrumb_schema([
            ("Home", "/"),
            ("Test series", reverse("public_series")),
            (series.title, reverse("public_series_detail", args=[series.pk])),
        ])
        if self.request.user.is_authenticated and getattr(self.request.user, "is_student", False):
            context["owned"] = (has_series_access(self.request.user, series)
                                or has_complimentary_access(self.request.user, series))
        return context

