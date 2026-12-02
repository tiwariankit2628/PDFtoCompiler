"""Founder workspace for the page-wise library: upload, review, add questions."""
from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.core.exam_targets import ExamTarget, ExamTrack, targets_for_track
from apps.core.founder_security import FounderRequiredMixin, founder_audit, lock_founder_for_write
from apps.questions import classroom_views
from apps.questions.models import AnswerStatus, Question, QuestionOption
from apps.questions.practice_views import _private_file_response

from .access import free_page_count
from .models import LibraryChapter, LibraryPage, LibraryPageQuestion
from .pdf_import import import_chapter_pages



def max_pdf_bytes():
    """Ceiling for one chapter PDF; the operator can lower it in .env."""
    from django.conf import settings

    try:
        return max(1, int(getattr(settings, "MAX_LIBRARY_PDF_MB", 50))) * 1024 * 1024
    except (TypeError, ValueError):
        return 50 * 1024 * 1024

OPTION_KEYS = ("A", "B", "C", "D")


def _founder_context(**values):
    from django.utils import timezone
    return {"section": "library", "now": timezone.now(), **values}


def chapter_pdf_problem(upload):
    """Why this upload cannot be stored, or ``None`` when it is acceptable.

    The extension is only a claim: the first five bytes are checked as well, so
    a renamed HTML or ZIP file never reaches the disk.
    """
    if upload is None:
        return "Choose the chapter PDF."
    if not upload.name.lower().endswith(".pdf"):
        return "Only a PDF can be uploaded."
    ceiling = max_pdf_bytes()
    if upload.size > ceiling:
        return (f"That PDF is larger than {ceiling // (1024 * 1024)} MB. "
                "Upload one chapter at a time.")
    header = upload.read(5)
    upload.seek(0)
    if header != b"%PDF-":
        return "That file is not a PDF. Export the chapter as PDF and try again."
    return None


class FounderLibraryView(FounderRequiredMixin, View):
    """List every uploaded chapter and accept a new one."""

    template_name = "founder/library.html"

    def get(self, request):
        chapters = (LibraryChapter.objects
                    .annotate(page_total=Count("pages", distinct=True),
                              question_total=Count("pages__links", distinct=True))
                    .order_by("track", "class_level", "number"))
        return render(request, self.template_name, _founder_context(
            chapters=chapters, free_pages=free_page_count(),
            class_choices=LibraryChapter.ClassLevel.choices,
            target_choices=ExamTarget.choices, track_choices=ExamTrack.choices))

    def post(self, request):
        upload = request.FILES.get("pdf_file")
        try:
            class_level = int(request.POST.get("class_level", ""))
            number = int(request.POST.get("number", ""))
        except (TypeError, ValueError):
            messages.error(request, "Choose the class and type the chapter number.")
            return redirect("founder:library")
        title = (request.POST.get("title") or "").strip()[:200]
        subject = (request.POST.get("subject") or "Biology").strip()[:150]
        raw_track = request.POST.get("track") or ExamTrack.NEET
        if raw_track not in ExamTrack.values:
            messages.error(request, "Choose a valid exam track.")
            return redirect("founder:library")
        if class_level not in LibraryChapter.ClassLevel.values or not 1 <= number <= 60:
            messages.error(request, "Use class 11 or 12 and a chapter number between 1 and 60.")
            return redirect("founder:library")
        if not title:
            messages.error(request, "Give the chapter a title.")
            return redirect("founder:library")
        problem = chapter_pdf_problem(upload)
        if problem:
            messages.error(request, problem)
            return redirect("founder:library")
        chapter = None
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                chapter = LibraryChapter.objects.create(
                    track=raw_track, subject=subject, class_level=class_level,
                    number=number, title=title, source_pdf=upload, created_by=user)
                founder_audit(user, "FOUNDER_LIBRARY_CHAPTER_UPLOADED",
                              f"Uploaded library chapter #{chapter.pk} "
                              f"(class {class_level}, chapter {number}).")
        except Exception:
            if chapter is not None and chapter.pk and chapter.source_pdf:
                try:
                    chapter.source_pdf.storage.delete(chapter.source_pdf.name)
                except OSError:
                    pass
            raise
        try:
            created, refreshed = import_chapter_pages(chapter)
            messages.success(request, f"{created + refreshed} page(s) read from the PDF. "
                                      "Open a page to add its questions.")
        except Exception:
            messages.error(request, "The PDF was saved but its pages could not be read. "
                                    "Open the chapter and try again.")
        return redirect("founder:library_chapter", pk=chapter.pk)


class FounderLibraryChapterView(FounderRequiredMixin, View):
    template_name = "founder/library_chapter.html"

    def get_chapter(self, pk):
        return get_object_or_404(LibraryChapter.objects.select_related("created_by"), pk=pk)

    def get(self, request, pk):
        chapter = self.get_chapter(pk)
        pages = list(chapter.pages.order_by("sequence"))
        counts = {row["page_id"]: row["total"] for row in
                  LibraryPageQuestion.objects.filter(page__chapter=chapter)
                  .values("page_id").annotate(total=Count("id"))}
        return render(request, self.template_name, _founder_context(
            chapter=chapter,
            rows=[{"page": page, "questions": counts.get(page.pk, 0),
                   "free": page.sequence <= free_page_count()} for page in pages],
            free_pages=free_page_count()))

    def post(self, request, pk):
        chapter = self.get_chapter(pk)
        action = request.POST.get("action")
        if action not in ("reimport", "toggle", "delete"):
            raise Http404()
        with transaction.atomic():
            user = lock_founder_for_write(request)
            chapter = LibraryChapter.objects.select_for_update().get(pk=pk)
            if action == "toggle":
                chapter.is_active = not chapter.is_active
                chapter.save(update_fields=["is_active"])
                founder_audit(user, "FOUNDER_LIBRARY_CHAPTER_VISIBILITY",
                              f"{'Showed' if chapter.is_active else 'Hid'} library chapter #{chapter.pk}.")
                messages.success(request, "Chapter is now visible to students."
                                 if chapter.is_active else "Chapter is hidden from students.")
            elif action == "reimport":
                created, refreshed = import_chapter_pages(chapter)
                founder_audit(user, "FOUNDER_LIBRARY_CHAPTER_REIMPORTED",
                              f"Re-read library chapter #{chapter.pk}: {created} new, {refreshed} refreshed.")
                messages.success(request, f"Pages re-read ({created} new, {refreshed} refreshed).")
            else:
                if chapter.pages.exclude(links__isnull=True).exists():
                    messages.error(request, "Remove the page questions before deleting this chapter.")
                else:
                    founder_audit(user, "FOUNDER_LIBRARY_CHAPTER_DELETED",
                                  f"Deleted library chapter #{chapter.pk}.")
                    chapter.delete()
                    messages.success(request, "Chapter and its page images were deleted.")
                    return redirect("founder:library")
        return redirect("founder:library_chapter", pk=pk)


class FounderLibraryPageView(FounderRequiredMixin, View):
    """One page: its image, the questions already written, and a quick add form."""

    template_name = "founder/library_page.html"

    def get_page(self, pk):
        return get_object_or_404(LibraryPage.objects.select_related("chapter"), pk=pk)

    def get(self, request, pk):
        page = self.get_page(pk)
        links = list(page.links.select_related("question").order_by("order", "pk"))
        return render(request, self.template_name, _founder_context(
            page=page, chapter=page.chapter, links=links, free=page.sequence <= free_page_count(),
            free_pages=free_page_count()))

    def post(self, request, pk):
        page = self.get_page(pk)
        action = request.POST.get("action", "add")
        if action == "remove":
            raw = str(request.POST.get("link", "")).strip()
            with transaction.atomic():
                user = lock_founder_for_write(request)
                link = page.links.filter(pk=raw).first() if raw.isdecimal() else None
                if link is not None:
                    founder_audit(user, "FOUNDER_LIBRARY_QUESTION_REMOVED",
                                  f"Removed a question from library page #{page.pk}.")
                    link.delete()
                    messages.success(request, "Question removed from this page.")
            return redirect("founder:library_page", pk=page.pk)
        text = (request.POST.get("question_text") or "").strip()
        options = [(key, (request.POST.get(f"option_{key.lower()}") or "").strip())
                   for key in OPTION_KEYS]
        correct = (request.POST.get("correct") or "").strip().upper()
        if not text or any(not value for _, value in options):
            messages.error(request, "Write the question and all four choices.")
            return redirect("founder:library_page", pk=page.pk)
        if correct not in OPTION_KEYS:
            messages.error(request, "Choose which choice is correct.")
            return redirect("founder:library_page", pk=page.pk)
        with transaction.atomic():
            user = lock_founder_for_write(request)
            question = Question.objects.create(
                category=classroom_views._classroom_category(),
                target_type=targets_for_track(page.chapter.track)[0],
                subject=page.chapter.subject or "Biology",
                chapter=(page.chapter.title or "")[:150],
                topic=f"Class {page.chapter.class_level} · Chapter {page.chapter.number}",
                question_text=text,
                question_type=Question.QuestionType.MCQ_SINGLE,
                answer_status=AnswerStatus.MANUALLY_VERIFIED,
                key_verified=True,
                creator=user,
            )
            for index, (key, value) in enumerate(options):
                QuestionOption.objects.create(question=question, option_key=key,
                                              option_text=value, is_correct=key == correct,
                                              order=index)
            order = (page.links.count() or 0) + 1
            LibraryPageQuestion.objects.create(page=page, question=question, order=order)
            founder_audit(user, "FOUNDER_LIBRARY_QUESTION_ADDED",
                          f"Added question #{question.pk} to library page #{page.pk}.")
        messages.success(request, "Question saved on this page.")
        return redirect("founder:library_page", pk=page.pk)


class FounderLibraryPageImageView(FounderRequiredMixin, View):
    """The founder may open every page image, including locked ones."""

    def get(self, request, pk):
        page = get_object_or_404(LibraryPage, pk=pk)
        return _private_file_response(page.image, "image/jpeg")
