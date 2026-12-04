"""Student-facing page-wise library."""
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.core.permissions import StudentRequiredMixin
from apps.questions.practice_views import _private_file_response

from .access import can_read_page, free_page_count, has_library_access, page_is_free
from .models import LibraryAnswer, LibraryChapter, LibraryPage


def _answered_by_page(user, chapter):
    """page_id -> {"answered": n, "correct": n} for one chapter."""
    rows = (LibraryAnswer.objects
            .filter(user=user, page__chapter=chapter)
            .values("page_id")
            .annotate(answered=Count("id"), correct=Count("id", filter=Q(is_correct=True))))
    return {row["page_id"]: row for row in rows}


class LibraryIndexView(StudentRequiredMixin, View):
    """Every active chapter of the student's track, grouped by class."""

    template_name = "library/index.html"

    def get(self, request):
        chapters = list(
            LibraryChapter.objects
            .filter(track=request.user.exam_track, is_active=True)
            .annotate(page_total=Count("pages", distinct=True),
                      question_total=Count("pages__links", distinct=True))
            .order_by("class_level", "number"))
        answered = (LibraryAnswer.objects
                    .filter(user=request.user, page__chapter__in=chapters)
                    .values("page__chapter_id")
                    .annotate(answered=Count("id"), correct=Count("id", filter=Q(is_correct=True))))
        by_chapter = {row["page__chapter_id"]: row for row in answered}
        groups = []
        for chapter in chapters:
            progress = by_chapter.get(chapter.pk, {})
            bucket = next((group for group in groups
                           if group["class_level"] == chapter.class_level), None)
            if bucket is None:
                bucket = {"class_level": chapter.class_level,
                          "label": chapter.get_class_level_display(), "chapters": []}
                groups.append(bucket)
            bucket["chapters"].append({
                "chapter": chapter,
                "pages": chapter.page_total,
                "questions": chapter.question_total,
                "answered": progress.get("answered", 0),
                "correct": progress.get("correct", 0),
            })
        return render(request, self.template_name, {
            "groups": groups,
            "unlocked": has_library_access(request.user),
            "free_pages": free_page_count(),
        })


class LibraryChapterView(StudentRequiredMixin, View):
    """Page grid for one chapter, with the lock state of every page."""

    template_name = "library/chapter.html"

    def get(self, request, pk):
        chapter = get_object_or_404(
            LibraryChapter.objects.filter(track=request.user.exam_track, is_active=True), pk=pk)
        pages = list(chapter.pages.order_by("sequence"))
        progress = _answered_by_page(request.user, chapter)
        unlocked = has_library_access(request.user)
        rows = []
        for page in pages:
            entry = progress.get(page.pk, {})
            rows.append({
                "page": page,
                "free": page_is_free(page),
                "readable": page_is_free(page) or unlocked,
                "answered": entry.get("answered", 0),
                "correct": entry.get("correct", 0),
            })
        return render(request, self.template_name, {
            "chapter": chapter, "rows": rows, "unlocked": unlocked,
            "free_pages": free_page_count(),
        })


class LibraryPageView(StudentRequiredMixin, View):
    """One printed page and its questions; answering happens in place."""

    template_name = "library/page.html"

    def get_page(self, request, pk):
        page = get_object_or_404(
            LibraryPage.objects.select_related("chapter").filter(
                pk=pk, chapter__track=request.user.exam_track, chapter__is_active=True), pk=pk)
        return page

    def get(self, request, pk):
        page = self.get_page(request, pk)
        readable = can_read_page(request.user, page)
        links = list(page.links.select_related("question").order_by("order", "pk")) if readable else []
        answers = {row.question_id: row for row in LibraryAnswer.objects.filter(
            user=request.user, page=page)} if readable else {}
        cards = []
        for link in links:
            question = link.question
            cards.append({
                "question": question,
                "options": list(question.options.order_by("order", "option_key")),
                "answer": answers.get(question.pk),
            })
        siblings = list(page.chapter.pages.order_by("sequence").values_list("pk", flat=True))
        position = siblings.index(page.pk) if page.pk in siblings else 0
        return render(request, self.template_name, {
            "page": page,
            "chapter": page.chapter,
            "readable": readable,
            "free": page_is_free(page),
            "cards": cards,
            "previous": siblings[position - 1] if position > 0 else None,
            "next": siblings[position + 1] if position + 1 < len(siblings) else None,
            "free_pages": free_page_count(),
        })

    def post(self, request, pk):
        page = self.get_page(request, pk)
        if not can_read_page(request.user, page):
            raise Http404("This page is locked.")
        raw_question = str(request.POST.get("question", "")).strip()
        chosen = str(request.POST.get("option", "")).strip().upper()
        if not raw_question.isdecimal() or len(chosen) > 4 or not chosen.isalnum():
            return redirect(reverse("library:page", args=[page.pk]))
        link = page.links.select_related("question").filter(question_id=int(raw_question)).first()
        if link is None:
            return redirect(reverse("library:page", args=[page.pk]))
        question = link.question
        option = question.options.filter(option_key__iexact=chosen).first()
        if option is None:
            return redirect(reverse("library:page", args=[page.pk]))
        LibraryAnswer.objects.update_or_create(
            user=request.user, question=question,
            defaults={"page": page, "chosen_key": option.option_key,
                      "is_correct": bool(option.is_correct)},
        )
        return redirect(f"{reverse('library:page', args=[page.pk])}#question-{question.pk}")


class LibraryPageImageView(StudentRequiredMixin, View):
    """Serve a page image only to a reader who is allowed to see it."""

    def get(self, request, pk):
        page = get_object_or_404(
            LibraryPage.objects.select_related("chapter").filter(
                pk=pk, chapter__track=request.user.exam_track, chapter__is_active=True), pk=pk)
        if not can_read_page(request.user, page):
            raise Http404("This page is locked.")
        return _private_file_response(page.image, "image/jpeg")
