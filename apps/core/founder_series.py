"""Founder-only series authoring, using private reviewed PDF snapshots.

The founder may manage their own uploaded source papers, never students' private
practice papers. Existing attempts, grants and published question snapshots are
not overwritten by these operations.
"""
import logging
import uuid
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from apps.core.exam_targets import ExamTarget, ExamTrack, track_for_target
from apps.exams.models import Category, Exam, ExamAttempt, ExamPattern, SeriesSlot, TestSeries
from apps.exams.patterns import (apply_section_types, check_paper_questions, integer_key_problems,
                                 plan_by_number)
from apps.exams.series import (series_content_complete, series_keys_confirmed,
                               series_on_sale, slot_content_ready, slot_is_free)
from apps.exams.series_diagnostics import explain_series, slot_blockers
from apps.payments.comp_access import DURATIONS as ACCESS_DURATIONS
from apps.payments.models import PackCheckout, PackPayment, SeriesAccess
from apps.questions.classroom_forms import ClassroomPaperUploadForm, SeriesCreateForm
from apps.questions import classroom_views
from apps.questions.extractor import PDFQuestionExtractor
from apps.questions.models import AnswerStatus, ExtractedFigure, ExtractedQuestion, QuestionPaperUpload
from apps.questions.presentation import decorate_staged_question
from apps.questions import solutions as solution_service
from apps.questions.solutions import solution_rows
from apps.questions.private_storage import private_practice_storage
from .founder_metrics import CAPTURED

logger = logging.getLogger(__name__)
from .founder_security import FounderRequiredMixin, founder_audit, lock_founder_for_write


def context(**values):
    return {"section": "series", "now": timezone.now(), **values}


class SeriesForm(forms.Form):
    title = forms.CharField(label="Series name", max_length=120)
    track = forms.ChoiceField(label="Exam track", choices=ExamTrack.choices)
    subject = forms.CharField(label="Subject or chapter", max_length=150, required=False)
    description = forms.CharField(label="Description", required=False, max_length=2000,
                                  widget=forms.Textarea(attrs={"rows": 3}))
    expected_tests = forms.IntegerField(label="Number of tests", min_value=1, max_value=500, initial=16,
                                        help_text="You can create up to 500 slots per series. Empty slots are not tests.")
    price = forms.DecimalField(label="One-time price in rupees", min_value=0, max_value=1000000,
                               decimal_places=2, max_digits=9, initial=0,
                               help_text="Enter 0 for a completely free series. Payments remain test-mode only.")
    free_test_count = forms.IntegerField(label="Number of free tests", min_value=0, max_value=500, initial=1,
                                          help_text="The first N tests are free. A zero-price series is entirely free.")
    release_mode = forms.ChoiceField(label="Publishing policy", choices=[
        (TestSeries.ReleaseMode.INCREMENTAL, "Publish ready tests individually"),
        (TestSeries.ReleaseMode.TOGETHER, "Publish only when all tests are ready"),
    ])
    pattern = forms.ModelChoiceField(label="Exam pattern", required=False, queryset=ExamPattern.objects.none(),
        empty_label="No pattern check (not recommended for JEE/NEET)",
        help_text="A pattern fixes the sections, question count, marking and integer-only answers. "
                  "Every uploaded paper is checked against it before a test can be published.")

    def __init__(self, *args, series=None, **kwargs):
        self.series = series
        super().__init__(*args, **kwargs)
        # Every active pattern is listed so switching the track never shows an
        # empty menu; a pattern from the wrong track is refused by clean_pattern.
        self.fields["pattern"].queryset = ExamPattern.objects.filter(is_active=True)
        if series:
            self.fields["track"].disabled = True
            self.initial["track"] = series.track
            if series.release_mode == TestSeries.ReleaseMode.LEGACY:
                self.fields["release_mode"].choices = [(TestSeries.ReleaseMode.LEGACY, "Keep existing free-first / complete-pack policy"),
                                                        *self.fields["release_mode"].choices]
            if not self.is_bound:
                self.initial.update(title=series.title, track=series.track, subject=series.subject,
                    description=series.description, expected_tests=series.expected_tests,
                    price=Decimal(series.price_paise) / 100, free_test_count=series.free_test_count,
                    release_mode=series.release_mode, pattern=series.pattern_id)

    def clean_pattern(self):
        pattern = self.cleaned_data.get("pattern")
        track = self.cleaned_data.get("track") or (self.series.track if self.series else None)
        if pattern is not None and track is not None and pattern.track != track:
            raise forms.ValidationError(f"{pattern.name} belongs to a different exam track.")
        return pattern

    def clean(self):
        data = super().clean()
        if data.get("free_test_count") is not None and data.get("expected_tests") is not None:
            if data["free_test_count"] > data["expected_tests"]:
                self.add_error("free_test_count", "Free tests cannot exceed the number of tests.")
        return data


def _series_has_records(series):
    checkouts = PackCheckout.objects.filter(Q(series=series) | Q(series__isnull=True, product=series.legacy_product)) if series.legacy_product else PackCheckout.objects.filter(series=series)
    return checkouts.exists() or ExamAttempt.objects.filter(exam__series_slot__series=series).exists()


def _save_series(user, form, series=None):
    data = form.cleaned_data
    creating = series is None
    if creating:
        series = TestSeries(track=data["track"], is_active=False)
    else:
        series = TestSeries.objects.select_for_update().get(pk=series.pk)
        if series.track != data["track"]:
            raise ValidationError("The track of an existing series cannot be changed.")
        if data["expected_tests"] < series.expected_tests and _series_has_records(series):
            raise ValidationError("Cannot reduce promised test slots after an attempt or checkout; existing records are protected.")
        if (series.is_active and series.release_mode == TestSeries.ReleaseMode.TOGETHER
                and data["expected_tests"] > series.expected_tests
                and data["release_mode"] == TestSeries.ReleaseMode.TOGETHER):
            raise ValidationError("For a published all-at-once series, switch to individual release before adding slots. Existing tests remain available.")
        if data["expected_tests"] < series.expected_tests:
            trailing = series.slots.select_for_update().filter(position__gt=data["expected_tests"])
            if trailing.filter(Q(exam__isnull=False) | Q(source_paper__isnull=False)).exists():
                raise ValidationError("Cannot remove slots containing a PDF or test. Their review work is protected.")
            trailing.delete()
        if series.is_active and data["release_mode"] == TestSeries.ReleaseMode.TOGETHER:
            if data["expected_tests"] != series.expected_tests or not series_content_complete(series):
                raise ValidationError("All tests must be ready before switching a published series to all-at-once release.")
    series.title = data["title"]
    series.subject = data["subject"]
    series.description = data["description"]
    series.expected_tests = data["expected_tests"]
    series.free_test_count = data["free_test_count"]
    series.price_paise = int(data["price"] * 100)
    series.release_mode = data["release_mode"]
    pattern = data.get("pattern")
    if pattern is not None and pattern.track != data["track"]:
        raise ValidationError("The exam pattern belongs to a different exam track.")
    series.pattern = pattern
    series.full_clean()
    series.save()
    existing = set(series.slots.values_list("position", flat=True))
    SeriesSlot.objects.bulk_create([SeriesSlot(series=series, position=i)
                                   for i in range(1, series.expected_tests + 1) if i not in existing])
    founder_audit(user, "FOUNDER_SERIES_CREATED" if creating else "FOUNDER_SERIES_UPDATED",
                  f"{'Created' if creating else 'Updated'} series #{series.pk}.")
    return series


class FounderSeriesCreateView(FounderRequiredMixin, View):
    def get(self, request):
        return render(request, "founder/series_form.html", context(form=SeriesForm(), creating=True))

    def post(self, request):
        form = SeriesForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    user = lock_founder_for_write(request)
                    series = _save_series(user, form)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Draft series created. Upload one PDF for each test.")
                return redirect("founder:series_detail", pk=series.pk)
        return render(request, "founder/series_form.html", context(form=form, creating=True))


class FounderSeriesEditView(FounderRequiredMixin, View):
    def get(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        return render(request, "founder/series_form.html", context(form=SeriesForm(series=series), series=series))

    def post(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        form = SeriesForm(request.POST, series=series)
        if form.is_valid():
            try:
                with transaction.atomic():
                    user = lock_founder_for_write(request)
                    series = _save_series(user, form, series)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Series settings saved. Existing checkouts retain their recorded price.")
                return redirect("founder:series_detail", pk=series.pk)
        return render(request, "founder/series_form.html", context(form=form, series=series))


class FounderSeriesDetailView(FounderRequiredMixin, View):
    def get(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        rows = []
        for slot in series.slots.select_related("series", "exam", "source_paper", "source_paper__uploaded_by"):
            content = slot_content_ready(slot) if slot.exam_id else False
            ready = bool(content and series_keys_confirmed(slot.exam))
            problems = slot_blockers(slot) if slot.exam_id else []
            rows.append({"slot": slot, "ready": ready, "problems": problems,
                         "own_source": bool(slot.source_paper_id and slot.source_paper.uploaded_by_id == request.user.pk)})
        purchases = PackPayment.objects.filter(status__in=CAPTURED, checkout__series=series)
        if series.legacy_product:
            purchases = PackPayment.objects.filter(Q(checkout__series=series) | Q(checkout__series__isnull=True, checkout__product=series.legacy_product), status__in=CAPTURED)
        return render(request, "founder/series_detail.html", context(series=series, rows=rows,
            assigned=sum(bool(r["slot"].exam_id) for r in rows), ready_count=sum(r["ready"] for r in rows),
            complete=series_content_complete(series), on_sale=series_on_sale(series),
            sale_blockers=explain_series(series)["blockers"],
            attempts=ExamAttempt.objects.filter(exam__series_slot__series=series).count(),
            buyers=purchases.values("checkout__user_id").distinct().count(),
            complimentary=SeriesAccess.objects.filter(series=series).select_related("user", "granted_by"),
            access_reasons=SeriesAccess.Reason.choices, access_durations=ACCESS_DURATIONS))


class FounderSeriesVisibilityView(FounderRequiredMixin, View):
    def post(self, request, pk):
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
            action = request.POST.get("action")
            if action == "publish":
                slots = list(series.slots.select_related("series", "exam"))
                any_ready = any(slot_content_ready(s) and series_keys_confirmed(s.exam) for s in slots if s.exam_id)
                if not any_ready:
                    messages.error(request, "Publish at least one reviewed test with confirmed keys first.")
                elif series.release_mode == TestSeries.ReleaseMode.TOGETHER and not series_content_complete(series):
                    messages.error(request, "All tests and confirmed keys must be ready for this publishing policy.")
                else:
                    series.is_active = True
                    series.save(update_fields=["is_active"])
                    founder_audit(user, "FOUNDER_SERIES_PUBLISHED", f"Published series #{series.pk}.")
                    messages.success(request, "Series is now visible to students on the matching track.")
            elif action == "archive":
                if _series_has_records(series):
                    messages.error(request, "This series has attempts or checkouts and cannot be hidden here; their access is protected.")
                else:
                    series.is_active = False
                    series.save(update_fields=["is_active"])
                    founder_audit(user, "FOUNDER_SERIES_ARCHIVED", f"Archived series #{series.pk}.")
                    messages.success(request, "Series moved to draft. Its PDFs and tests were retained.")
            else:
                raise Http404()
        return redirect("founder:series_detail", pk=pk)


class FounderSeriesReorderView(FounderRequiredMixin, View):
    """Move or swap unpublished sources without changing existing tests."""
    def post(self, request, series_pk, pk):
        raw = request.POST.get("position", "")
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 3:
            messages.error(request, "Choose a valid destination test number.")
            return redirect("founder:series_detail", pk=series_pk)
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
            slot = get_object_or_404(SeriesSlot.objects.select_for_update(), pk=pk, series=series,
                                     source_paper__uploaded_by=user)
            destination = SeriesSlot.objects.select_for_update().filter(
                series=series, position=int(raw)).first()
            if not destination:
                messages.error(request, "Choose a test number in this series.")
            elif destination.pk == slot.pk:
                messages.info(request, "The paper is already at that test number.")
            elif slot.exam_id or destination.exam_id:
                messages.error(request, "Published tests cannot be reordered; their access and results are protected.")
            elif destination.source_paper_id and destination.source_paper.uploaded_by_id != user.pk:
                messages.error(request, "A paper owned by another author cannot be moved here.")
            else:
                source_id, destination_id = slot.source_paper_id, destination.source_paper_id
                # Both OneToOne constraints are immediate; clear before swapping
                # and restore within one transaction so review work is never lost.
                slot.source_paper_id = None
                slot.save(update_fields=["source_paper"])
                if destination_id:
                    destination.source_paper_id = None
                    destination.save(update_fields=["source_paper"])
                    slot.source_paper_id = destination_id
                    slot.save(update_fields=["source_paper"])
                destination.source_paper_id = source_id
                destination.save(update_fields=["source_paper"])
                founder_audit(user, "FOUNDER_SERIES_PAPERS_REORDERED", f"Reordered draft papers in series #{series.pk}.")
                messages.success(request, "Draft paper order saved. Published tests were not changed.")
        return redirect("founder:series_detail", pk=series_pk)


class FounderSeriesReleaseKeysView(FounderRequiredMixin, View):
    def post(self, request, pk):
        with transaction.atomic():
            user = lock_founder_for_write(request)
            slot = get_object_or_404(SeriesSlot.objects.select_for_update(), pk=pk, exam__isnull=False)
            exam = Exam.objects.select_for_update().get(pk=slot.exam_id)
            if not exam.allow_review_answers:
                exam.allow_review_answers = True
                exam.save(update_fields=["allow_review_answers"])
                founder_audit(user, "FOUNDER_SERIES_KEYS_RELEASED", f"Released keys for series test #{slot.pk}.")
        messages.success(request, "Keys released. Existing scores were not changed.")
        return redirect("founder:series_detail", pk=slot.series_id)


class FounderSeriesUploadView(FounderRequiredMixin, View):
    def get_slot(self, series_pk, pk):
        return get_object_or_404(SeriesSlot.objects.select_related("series", "source_paper"), pk=pk, series_id=series_pk)

    def get(self, request, series_pk, pk):
        slot = self.get_slot(series_pk, pk)
        if slot.exam_id or slot.source_paper_id:
            messages.info(request, "This slot already has a source or published test.")
            return redirect("founder:series_detail", pk=series_pk)
        form = ClassroomPaperUploadForm(user=request.user, initial={
            "title": f"{slot.series.title} - Test {slot.position}", "subject": slot.series.subject,
            "target_type": "neet" if slot.series.track == "neet" else "jee_main", "image_first": True})
        return render(request, "founder/paper_upload.html", context(slot=slot, form=form))

    def post(self, request, series_pk, pk):
        slot = self.get_slot(series_pk, pk)
        form = ClassroomPaperUploadForm(request.POST, request.FILES, user=request.user)
        if form.is_valid() and track_for_target(form.cleaned_data["target_type"]) != slot.series.track:
            form.add_error("target_type", "The paper target must match this series track.")
        if not form.is_valid():
            return render(request, "founder/paper_upload.html", context(slot=slot, form=form))
        data = form.cleaned_data
        paper = None
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
                slot = get_object_or_404(SeriesSlot.objects.select_for_update(), pk=pk, series=series)
                if slot.exam_id or slot.source_paper_id:
                    messages.error(request, "This slot already has a paper or test; nothing was replaced.")
                    return redirect("founder:series_detail", pk=series.pk)
                if track_for_target(data["target_type"]) != series.track:
                    raise PermissionDenied()
                upload = data["pdf_file"]
                paper = QuestionPaperUpload(title=data["title"], category=data["category"] or classroom_views._classroom_category(),
                    subject=data["subject"], target_type=data["target_type"], uploaded_by=user,
                    is_classroom_private=True, private_pdf_file=upload, file_size_bytes=upload.size,
                    total_pages=form.pdf_page_count, image_first=data["image_first"],
                    extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL)
                paper.save()
                slot.source_paper = paper
                slot.save(update_fields=["source_paper"])
                founder_audit(user, "FOUNDER_SERIES_PDF_UPLOADED", f"Uploaded a source for series test #{slot.pk}.")
        except Exception:
            field = paper.private_pdf_file if paper is not None else None
            if field and getattr(field, "_committed", False):
                try:
                    field.storage.delete(field.name)
                except OSError:
                    pass
            raise
        # Extraction can be slow: source and its slot are already safely saved,
        # and the account lock is not held during the work.
        count = PDFQuestionExtractor(paper).extract()
        if count:
            messages.success(request, f"Extracted {count} questions. Check each against the original PDF.")
        else:
            messages.warning(request, "No structured questions found. The PDF is saved; inspect it or add questions manually.")
        return redirect("founder:paper_review", pk=paper.pk)


def _owned_private_paper(user, **lookup):
    """The founder's own private paper, with or without a series slot.

    A standalone "Create from PDF" review has no slot yet. The old helpers
    resolved everything through ``SeriesSlot``, so every image and edit URL of
    a standalone paper answered 404 and the review page rendered without a
    single original image. Ownership is now checked on the paper itself and the
    slot is returned only when one exists.
    """
    return get_object_or_404(QuestionPaperUpload.objects.select_related("uploaded_by"),
                             uploaded_by=user, is_classroom_private=True,
                             is_student_private=False, **lookup)


def owner_slot_for_paper(user, paper_id):
    paper = _owned_private_paper(user, pk=paper_id)
    return SeriesSlot.objects.select_related("series", "source_paper").filter(
        source_paper_id=paper.pk).first()


def owner_slot_for_question(user, question_id):
    question = get_object_or_404(
        ExtractedQuestion.objects.select_related("paper"), pk=question_id,
        paper__uploaded_by=user, paper__is_classroom_private=True,
        paper__is_student_private=False)
    return SeriesSlot.objects.select_related("series", "source_paper").filter(
        source_paper_id=question.paper_id).first()


def owner_slot_for_figure(user, figure_id):
    figure = get_object_or_404(
        ExtractedFigure.objects.select_related("paper"), pk=figure_id,
        paper__uploaded_by=user, paper__is_classroom_private=True,
        paper__is_student_private=False)
    return SeriesSlot.objects.select_related("series", "source_paper").filter(
        source_paper_id=figure.paper_id).first()


def ensure_review_crops(paper, questions, *, limit=3):
    """Render the source region of questions that were saved without a picture.

    A text-mode question is stored as recognised text; the extractor only keeps
    an image when it believes the text is incomplete. The reviewer still has to
    compare the text with the paper, so the saved region is rendered from the
    private PDF on the first review and kept for later visits.
    """
    missing = [question for question in questions
               if not any(getattr(figure, "private_image", None) or getattr(figure, "image", None)
                          for figure in question.figures.all())]
    if not missing:
        return 0
    try:
        document = classroom_views._open_private_pdf(paper)
    except Http404:
        return 0
    from apps.questions.image_first import render_question_crops
    created = 0
    try:
        for question in missing:
            regions = [region for region in (question.source_regions or [])
                       if isinstance(region, dict)][:limit]
            for index, (page_number, box, data) in enumerate(render_question_crops(document, regions)):
                figure = ExtractedFigure(paper=paper, question=question, page_number=page_number,
                                         order=index, source="stem-source",
                                         bounding_box=box or [])
                figure.private_image.save(f"question_{question.pk}_region_{index}.png",
                                          ContentFile(data), save=False)
                figure.save()
                # The instance was loaded with a figures prefetch; drop it so the
                # new crop is visible without another query per question.
                cache = getattr(question, "_prefetched_objects_cache", None)
                if cache and "figures" in cache:
                    del cache["figures"]
                created += 1
    finally:
        document.close()
    return created


class FounderPublishForm(SeriesCreateForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("position")  # position is selected by the protected slot URL


class FounderPaperReviewView(FounderRequiredMixin, View):
    """Review one private source and publish it as a slot's immutable test.

    Subclasses (the admin Test Studio) change only how the slot is resolved and
    where the founder is returned; the review, key confirmation and snapshot
    rules stay identical for every series entry point.
    """

    template_name = "founder/paper_review.html"

    def resolve_slot(self, request, **kwargs):
        return owner_slot_for_paper(request.user, kwargs["pk"])

    def back_url(self, slot):
        return reverse("founder:series_detail", args=[slot.series_id])

    def review_url(self, slot):
        return reverse("founder:paper_review", args=[slot.source_paper_id])

    def published_redirect(self, request, slot):
        return redirect("founder:series_detail", pk=slot.series_id)

    def get_context(self, paper, slot, form=None):
        data = classroom_views._review_context(paper, form=form)
        # Rows saved by an older engine keep their old boundaries and crops;
        # deploying a fix does not rewrite them. Offer the founder a re-run, but
        # only when nobody has reviewed the paper yet.
        from apps.questions.extractor import EXTRACTION_ENGINE
        data["current_engine"] = EXTRACTION_ENGINE
        data["paper_engine"] = paper.extractor_version
        data["paper_from_older_engine"] = bool(paper.extractor_version
                                               and paper.extractor_version != EXTRACTION_ENGINE)
        data["reextract_available"] = (not slot.exam_id and paper_review_work(paper) == 0
                                       and paper.status != QuestionPaperUpload.ProcessingStatus.PROCESSING)
        if form is None:
            included = list(paper.extracted_questions.filter(include_in_practice=True).prefetch_related("figures").order_by("question_number", "id"))
            data["form"] = FounderPublishForm(questions=included, unassigned_count=paper.figures.filter(question__isnull=True).count())
        data["back_url"] = self.back_url(slot)
        # Read-only pattern audit for this screen: which declared section each
        # printed number falls in, what is missing, what contradicts the pattern.
        pattern = slot.series.pattern
        if pattern is not None:
            included_rows = list(paper.extracted_questions.filter(include_in_practice=True).order_by("question_number", "id"))
            try:
                data["pattern_report"] = check_paper_questions(pattern, included_rows)
            except ValueError as exc:  # a broken pattern is shown, never guessed at
                data["pattern_report"] = None
                data["pattern_error"] = str(exc)
            data["pattern"] = pattern
        return context(slot=slot, **data)

    def get(self, request, **kwargs):
        slot = self.resolve_slot(request, **kwargs)
        ensure_review_crops(
            slot.source_paper,
            list(slot.source_paper.extracted_questions.prefetch_related("figures")))
        return render(request, self.template_name, self.get_context(slot.source_paper, slot))

    def post(self, request, **kwargs):
        slot = self.resolve_slot(request, **kwargs)
        paper_id = slot.source_paper_id
        created_files = []
        form = None
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                user._founder_series_authoring = True
                series = TestSeries.objects.select_for_update().get(pk=slot.series_id)
                # The draft paper may have moved while this request was waiting
                # for locks. Publish the slot that still owns this exact source.
                slot = get_object_or_404(SeriesSlot.objects.select_for_update(), series=series,
                                         source_paper_id=paper_id, source_paper__uploaded_by=user)
                paper = classroom_views._locked_paper(user, paper_id)
                classroom_views._editable(paper)
                if slot.exam_id:
                    messages.error(request, "This test is already published; no existing snapshot was replaced.")
                    return redirect("founder:series_detail", pk=series.pk)
                if track_for_target(paper.target_type) != series.track:
                    raise ValidationError("The paper target does not match this series.")
                included = list(paper.extracted_questions.filter(include_in_practice=True).prefetch_related("figures").order_by("question_number", "id"))
                form = FounderPublishForm(request.POST, questions=included, unassigned_count=paper.figures.filter(question__isnull=True).count())
                if not form.is_valid():
                    return render(request, self.template_name, self.get_context(paper, slot, form))
                # The declared pattern is checked against the database rows the
                # founder is about to publish, not against this request. A
                # 90-question paper published as a 75-question product would
                # teach the wrong exam, so it is refused with a readable reason.
                pattern = series.pattern
                plan = None
                if pattern is not None:
                    report = check_paper_questions(pattern, included)
                    if not report.ok:
                        raise ValidationError("Pattern check failed. " + " ".join(report.blockers()))
                    key_problems = integer_key_problems(pattern, included, getattr(form, "answer_keys", {}) or {})
                    if key_problems:
                        raise ValidationError(" ".join(key_problems[:6]))
                    plan = plan_by_number(pattern)
                exam = Exam.objects.create(slug=f"series-{series.track}-{uuid.uuid4().hex}", title=paper.title,
                    category=paper.category, creator=user, status=Exam.ExamStatus.PUBLISHED,
                    subject=paper.subject, target_exam=paper.target_exam, target_type=paper.target_type,
                    is_free=slot_is_free(slot), duration_minutes=form.cleaned_data["duration_minutes"],
                    total_marks=Decimal("0.00"), passing_percentage=Decimal("0.00"), shuffle_questions=False,
                    shuffle_options=False, image_first_mode=paper.image_first,
                    strict_exam_mode=form.cleaned_data["strict_exam_mode"], show_result_immediately=True,
                    allow_review_answers=form.cleaned_data["show_results"],
                    answer_format=(pattern.answer_format if pattern else "decimal"),
                    decimal_places=(pattern.decimal_places if pattern else 6),
                    pattern_name=(pattern.name if pattern else ""),
                    description="Curated test series. Scores use human-confirmed answer keys.")
                classroom_views._copy_reviewed_questions(exam, paper, included, form.answer_keys, created_files, user, plan=plan)
                exam.recalculate_marks()
                slot.exam = exam
                slot.full_clean()
                slot.save(update_fields=["exam"])
                founder_audit(user, "FOUNDER_SERIES_TEST_PUBLISHED", f"Published series test #{slot.pk}.")
        except (ValueError, ValidationError) as exc:
            for name in created_files:
                private_practice_storage.delete(name)
            detail = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            if form is None:
                messages.error(request, detail)
                return redirect(self.review_url(slot))
            form.add_error(None, detail)
            return render(request, self.template_name, self.get_context(slot.source_paper, slot, form))
        except Exception:
            for name in created_files:
                private_practice_storage.delete(name)
            raise
        messages.success(request, "Reviewed test saved as a private snapshot. Existing tests and source review remain unchanged.")
        return self.published_redirect(request, slot)


class FounderPaperGuardMixin:
    """Reuse existing owner-scoped editing, additionally requiring step-up."""
    lookup = "paper"

    def dispatch(self, request, *args, **kwargs):
        pk = kwargs["pk"]
        lookup = {"paper": owner_slot_for_paper, "question": owner_slot_for_question,
                  "figure": owner_slot_for_figure}[self.lookup]
        request.founder_slot = lookup(request.user, pk)
        if request.method == "POST":
            with transaction.atomic():
                user = lock_founder_for_write(request)
                user._founder_series_authoring = True
                return super().dispatch(request, *args, **kwargs)
        request.user._founder_series_authoring = True
        return super().dispatch(request, *args, **kwargs)


class FounderApplyPatternView(FounderRequiredMixin, FounderPaperGuardMixin, View):
    """Set each staged question's type from the series' exam pattern.

    Extraction cannot always tell a fill-in-the-blank from a four-option MCQ, and
    guessing a type is what makes a published paper unanswerable. The pattern
    already says Q21-Q25 are numerical, so this applies that decision to the
    staged rows in one click. It never deletes text or options: a contradiction
    (four choices under a numerical section) is flagged for a human instead.
    """

    def post(self, request, pk):
        slot = owner_slot_for_paper(request.user, pk)
        if slot is None:
            raise Http404
        pattern = slot.series.pattern
        back = request.POST.get("next") or ""
        if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            back = reverse("founder:paper_review", args=[pk])
        if pattern is None:
            messages.error(request, "This series has no exam pattern. Choose one in the series settings first.")
            return redirect(back)
        if slot.exam_id:
            messages.error(request, "This test is already published; its snapshot cannot be re-typed.")
            return redirect(back)
        with transaction.atomic():
            user = lock_founder_for_write(request)
            user._founder_series_authoring = True
            questions = list(slot.source_paper.extracted_questions.select_for_update().order_by("question_number", "id"))
            applied, flagged = apply_section_types(pattern, questions)
            founder_audit(user, "FOUNDER_PATTERN_TYPES_APPLIED",
                          f"Paper {pk}: {len(applied)} type(s) set from pattern {pattern.pk}.")
        message = f"{len(applied)} question type(s) set from {pattern.name}."
        if flagged:
            message += f" {len(flagged)} numerical question(s) still show extracted choices and were flagged for a key check."
        messages.success(request, message)
        return redirect(back)


def paper_review_work(paper):
    """Count staged questions a human has already touched.

    A saved key, a review decision, a note or an approved copy is work nobody can
    recreate from the PDF, so anything that deletes and re-extracts those rows has
    to ask first. Everything else on the paper is the engine's own output.
    """
    return (paper.extracted_questions
            .exclude(status=ExtractedQuestion.Status.EXTRACTED,
                     answer_status=AnswerStatus.NEEDS_REVIEW,
                     approved_question__isnull=True,
                     correct_option="", explanation="", typed_key_verified=False)
            .count())


class FounderReextractPaperView(FounderRequiredMixin, FounderPaperGuardMixin, View):
    """Re-run extraction on a paper whose rows came from an older engine.

    Crops that span a whole section, a missing numerical block or an impossible
    question number are all decided once, at extraction time. Deploying a fix
    does not rewrite rows that were already saved, so the founder needs a way to
    run the current engine over the original PDF again without re-uploading it.

    Staged questions are deleted only when nobody has reviewed them. A key, a
    decision, an edit or a note is refused with a count, never overwritten.
    """

    def post(self, request, pk):
        slot = owner_slot_for_paper(request.user, pk)
        if slot is None:
            raise Http404
        back = request.POST.get("next") or ""
        if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
            back = reverse("founder:paper_review", args=[pk])
        paper = slot.source_paper
        if slot.exam_id:
            messages.error(request, "This test is already published; its snapshot is immutable. "
                                    "Upload the paper to an unpublished slot to re-extract it.")
            return redirect(back)
        if paper.status == QuestionPaperUpload.ProcessingStatus.PROCESSING:
            messages.warning(request, "Extraction is already running for this paper.")
            return redirect(back)
        touched = paper_review_work(paper)
        if touched:
            messages.error(
                request,
                f"{touched} question{'' if touched == 1 else 's'} on this paper already carry review work "
                "(a saved key, a decision, an edit or a note). Re-extraction would delete that, so it was "
                "not run. Upload a copy to start a clean extraction.")
            return redirect(back)
        files = [name for figure in paper.figures.all()
                 for name in ((figure.private_image.name if figure.private_image else ""),
                              (figure.image.name if figure.image else "")) if name]
        with transaction.atomic():
            user = lock_founder_for_write(request)
            user._founder_series_authoring = True
            paper = classroom_views._locked_paper(user, pk)
            classroom_views._editable(paper)
            paper.figures.all().delete()
            paper.extracted_questions.all().delete()
            paper.status = QuestionPaperUpload.ProcessingStatus.PENDING
            paper.questions_found = 0
            paper.questions_approved = 0
            paper.extractor_version = ""
            paper.ocr_used = False
            paper.extraction_log = "Re-extraction requested with the current layout engine."
            paper.save(update_fields=["status", "questions_found", "questions_approved",
                                      "extractor_version", "ocr_used", "extraction_log",
                                      "updated_at"])
            founder_audit(user, "FOUNDER_PAPER_REEXTRACTED",
                          f"Cleared staged questions for paper {pk} to re-run extraction.")
        for name in files:
            try:
                private_practice_storage.delete(name)
            except OSError:
                continue
        from apps.questions.tasks import extract_founder_series_paper

        try:
            extract_founder_series_paper.delay(paper.pk)
            messages.success(request, "Re-extraction is running in the background. Refresh this page "
                                      "in a minute to check the new question boundaries.")
        except Exception:
            # No broker: run it now so the founder is not left with an empty paper.
            logger.exception("Paper %s: could not queue re-extraction, running inline", pk)
            count = PDFQuestionExtractor(paper).extract()
            if count:
                messages.success(request, f"Re-extracted {count} question(s) with the current engine. "
                                          "Check every boundary and key again.")
            else:
                messages.error(request, "Re-extraction found no questions. The source PDF is unchanged; "
                                        "add questions manually or upload it again.")
        return redirect(back)


class FounderQuestionEditView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomQuestionEditView):
    lookup = "question"
    template_name = "founder/question_edit.html"
    review_url_name = "founder:paper_review"


class FounderQuestionIncludeView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomQuestionIncludeView):
    lookup = "question"
    review_url_name = "founder:paper_review"


class FounderQuestionAddView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomQuestionAddView):
    edit_url_name = "founder:question_edit"


class FounderPdfView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomPdfView):
    pass


class FounderSourcePageView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomSourcePageView):
    lookup = "question"


class FounderExtractedImageView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomExtractedImageView):
    lookup = "question"


class FounderFigureFileView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomFigureFileView):
    lookup = "figure"


class FounderFigureManageView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomFigureManageView):
    lookup = "question"
    template_name = "founder/figure_manage.html"
    figures_url_name = "founder:figures"


class FounderFigurePoolView(FounderRequiredMixin, FounderPaperGuardMixin, classroom_views.ClassroomFigurePoolView):
    template_name = "founder/figure_pool.html"
    pool_url_name = "founder:figure_pool"


# ============================================================================
# Admin-Controlled Test Series System (First Free, Rest Paid)
# ============================================================================

class AdminSeriesCreateForm(forms.ModelForm):
    """Admin creates a test series with N slots — first free, rest paid."""
    class Meta:
        model = TestSeries
        fields = ["title", "track", "subject", "description", "expected_tests",
                  "price", "free_test_count", "release_mode", "pattern"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "price": forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
        }

    price = forms.DecimalField(label="Series Price (₹)", min_value=0, max_value=1000000,
                               decimal_places=2, max_digits=9, initial=299.00,
                               help_text="Price for full series access. Tests beyond free count require this.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pattern"].queryset = ExamPattern.objects.filter(is_active=True)
        self.fields["pattern"].required = False
        self.fields["pattern"].help_text = ("Every uploaded paper is checked against this pattern "
                                            "before the test can be published.")

    def clean_pattern(self):
        pattern = self.cleaned_data.get("pattern")
        track = self.cleaned_data.get("track")
        if pattern is not None and track and pattern.track != track:
            raise forms.ValidationError(f"{pattern.name} belongs to a different exam track.")
        return pattern

    def clean_price(self):
        value = self.cleaned_data.get("price")
        return int(value * 100) if value else 0

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.price_paise = self.cleaned_data["price"]
        if commit:
            instance.save()
        return instance


class AdminSeriesSlotForm(forms.Form):
    """Configure a single slot — assign an existing exam or create from PDF."""
    action = forms.ChoiceField(choices=[("upload", "Upload PDF & Create Test"),
                                         ("link", "Link Existing Exam")],
                               initial="upload", widget=forms.HiddenInput())
    title = forms.CharField(label="Test Name", max_length=200, required=False)
    subject = forms.CharField(label="Subject", max_length=150, required=False)
    duration_minutes = forms.IntegerField(label="Duration (min)", min_value=1, max_value=1440, initial=60)
    total_marks = forms.DecimalField(label="Total Marks", max_digits=6, decimal_places=2, initial=100)
    passing_percentage = forms.DecimalField(label="Passing %", max_digits=5, decimal_places=2, initial=40)


class AdminSeriesManagementView(FounderRequiredMixin, View):
    """Dashboard: list all founder's series with quick actions."""
    def get(self, request):
        series_list = TestSeries.objects.all().order_by("-created_at")
        return render(request, "founder/series_management.html",
                      context(series_list=series_list))


class AdminSeriesCreateView(FounderRequiredMixin, View):
    """Create a new test series with empty slots."""
    def get(self, request):
        form = AdminSeriesCreateForm()
        return render(request, "founder/admin_series_create.html",
                      context(form=form, creating=True))

    def post(self, request):
        form = AdminSeriesCreateForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    user = lock_founder_for_write(request)
                    data = form.cleaned_data
                    series = TestSeries.objects.create(
                        title=data["title"], track=data["track"],
                        subject=data.get("subject", ""),
                        description=data.get("description", ""),
                        expected_tests=data["expected_tests"],
                        price_paise=data["price"],
                        free_test_count=data.get("free_test_count", 1),
                        release_mode=data.get("release_mode", TestSeries.ReleaseMode.INCREMENTAL),
                        is_active=False,
                    )
                    # Create empty slots
                    SeriesSlot.objects.bulk_create([
                        SeriesSlot(series=series, position=i)
                        for i in range(1, data["expected_tests"] + 1)
                    ])
                    founder_audit(user, "FOUNDER_SERIES_CREATED",
                                  f"Created admin series #{series.pk} with {data['expected_tests']} slots.")
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request,
                    f"Series created with {data['expected_tests']} test slots. Slot 1 is free, rest are paid.")
                return redirect("founder:admin_series_detail", pk=series.pk)
        return render(request, "founder/admin_series_create.html",
                      context(form=form, creating=True))


class AdminSeriesDetailView(FounderRequiredMixin, View):
    """Manage slots of a series — upload PDF per slot, configure exams."""
    def get(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        rows = []
        for slot in series.slots.select_related("series", "exam", "source_paper").order_by("position"):
            rows.append({
                "slot": slot,
                "has_exam": bool(slot.exam_id),
                "has_paper": bool(slot.source_paper_id),
                "is_free_slot": slot.position <= series.free_test_count,
                "question_count": slot.exam.exam_questions.count() if slot.exam_id else 0,
            })
        return render(request, "founder/admin_series_detail.html",
                      context(series=series, rows=rows,
                              assigned=sum(bool(r["slot"].exam_id) for r in rows)))

    def post(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        slot_position = int(request.POST.get("slot_position", 0))
        action = request.POST.get("slot_action")

        slot = get_object_or_404(SeriesSlot, series=series, position=slot_position)

        if action == "configure":
            form = AdminSeriesSlotForm(request.POST)
            if form.is_valid() and slot.exam_id:
                data = form.cleaned_data
                exam = slot.exam
                exam.title = data["title"] or exam.title
                exam.subject = data["subject"] or exam.subject
                exam.duration_minutes = data["duration_minutes"]
                exam.total_marks = data["total_marks"]
                exam.passing_percentage = data["passing_percentage"]
                exam.save()
                messages.success(request, f"Slot {slot_position} test settings updated.")
        return redirect("founder:admin_series_detail", pk=pk)


class AdminSlotPDFUploadView(FounderRequiredMixin, View):
    """Upload PDF for a specific slot and extract questions."""
    def get(self, request, series_pk, slot_pk):
        series = get_object_or_404(TestSeries, pk=series_pk)
        slot = get_object_or_404(SeriesSlot, pk=slot_pk, series=series)
        form = FounderPDFUploadForm()
        return render(request, "founder/admin_slot_pdf_upload.html",
                      context(series=series, slot=slot, form=form))

    def post(self, request, series_pk, slot_pk):
        series = get_object_or_404(TestSeries, pk=series_pk)
        slot = get_object_or_404(SeriesSlot, pk=slot_pk, series=series)
        form = FounderPDFUploadForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    user = lock_founder_for_write(request)
                    upload = data["pdf_file"]
                    paper = QuestionPaperUpload(
                        title=data["title"] or f"{series.title} - Test {slot.position}",
                        category=Category.objects.first() or Category.objects.create(name="General", slug="general"),
                        subject=data.get("subject", "") or series.subject,
                        target_type=data["target_type"],
                        uploaded_by=user,
                        is_classroom_private=True,
                        private_pdf_file=upload,
                        file_size_bytes=upload.size,
                        total_pages=0,
                        image_first=False,
                        extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL,
                        status=QuestionPaperUpload.ProcessingStatus.PENDING,
                    )
                    paper.save()
                    slot.source_paper = paper
                    slot.save(update_fields=["source_paper"])
            except Exception:
                field = paper.private_pdf_file if paper is not None else None
                if field and getattr(field, "_committed", False):
                    try:
                        field.storage.delete(field.name)
                    except OSError:
                        pass
                raise
            count = PDFQuestionExtractor(paper).extract()
            if count:
                messages.success(request, f"Extracted {count} question(s) for slot {slot.position}. Review before publishing.")
            else:
                messages.warning(request, "No structured questions found. PDF saved; add questions manually.")
            founder_audit(user, "FOUNDER_SERIES_PDF_UPLOADED",
                          f"Uploaded PDF for series #{series.pk} slot {slot.position}.")
            return redirect("founder:admin_slot_review", series_pk=series.pk, slot_pk=slot.pk, paper_id=paper.pk)
        return render(request, "founder/admin_slot_pdf_upload.html",
                      context(series=series, slot=slot, form=form))


class AdminSlotReviewView(FounderRequiredMixin, View):
    """Review extracted questions for a slot and publish the exam."""
    def get(self, request, series_pk, slot_pk, paper_id):
        series = get_object_or_404(TestSeries, pk=series_pk)
        slot = get_object_or_404(SeriesSlot, pk=slot_pk, series=series)
        paper = get_object_or_404(QuestionPaperUpload, pk=paper_id, uploaded_by=request.user,
                                  is_classroom_private=True, is_student_private=False)
        questions = list(paper.extracted_questions.prefetch_related("figures").order_by("question_number", "id"))
        for q in questions:
            decorate_staged_question(q, image_first=paper.image_first, private=True)
            q.practice_error = classroom_views.practice_question_error(q, allow_confirmed_crop_choices=True)
            q.preview_confirmed_key = classroom_views.confirmed_staged_key(q, AnswerStatus.MANUALLY_VERIFIED)
        return render(request, "founder/admin_slot_review.html",
                      context(series=series, slot=slot, paper=paper, questions=questions,
                              total=len(questions),
                              keyed=sum(bool(classroom_views.confirmed_staged_key(q, AnswerStatus.MANUALLY_VERIFIED)) for q in questions)))

    def post(self, request, series_pk, slot_pk, paper_id):
        series = get_object_or_404(TestSeries, pk=series_pk)
        slot = get_object_or_404(SeriesSlot, pk=slot_pk, series=series)
        paper = get_object_or_404(QuestionPaperUpload, pk=paper_id, uploaded_by=request.user,
                                  is_classroom_private=True, is_student_private=False)
        created_files = []
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                paper = classroom_views._locked_paper(user, paper_id)
                classroom_views._editable(paper)
                included = list(paper.extracted_questions.filter(include_in_practice=True)
                                .prefetch_related("figures").order_by("question_number", "id"))
                # Save answer keys
                for q in included:
                    key_key = f"key_{q.pk}"
                    include_key = f"include_{q.pk}"
                    q.include_in_practice = include_key in request.POST
                    if key_key in request.POST:
                        q.correct_option = request.POST[key_key].strip().upper()
                        q.answer_status = "manually_verified"
                        q.save(update_fields=["correct_option", "answer_status"])
                # Same pattern gate as the review screen: the declared paper
                # structure is checked from the stored rows before anything is
                # published, so this older screen cannot bypass it.
                pattern = series.pattern
                plan = None
                if pattern is not None:
                    report = check_paper_questions(pattern, included)
                    if not report.ok:
                        raise ValidationError("Pattern check failed. " + " ".join(report.blockers()))
                    key_problems = integer_key_problems(
                        pattern, included, {q.question_number: q.correct_option for q in included})
                    if key_problems:
                        raise ValidationError(" ".join(key_problems[:6]))
                    plan = plan_by_number(pattern)
                # Create exam for this slot
                exam = Exam.objects.create(
                    slug=f"series-{series.track}-{slot.pk}-{timezone.now().timestamp()}",
                    title=paper.title,
                    category=paper.category,
                    creator=user,
                    status=Exam.ExamStatus.PUBLISHED,
                    subject=paper.subject,
                    target_exam=paper.target_exam,
                    target_type=paper.target_type,
                    is_free=(slot.position <= series.free_test_count),
                    duration_minutes=int(request.POST.get("duration_minutes", 60)),
                    total_marks=Decimal(request.POST.get("total_marks", "100")),
                    passing_percentage=Decimal(request.POST.get("passing_percentage", "40")),
                    shuffle_questions=True,
                    shuffle_options=True,
                    image_first_mode=paper.image_first,
                    strict_exam_mode=False,
                    show_result_immediately=True,
                    allow_review_answers=True,
                    answer_format=(pattern.answer_format if pattern else "decimal"),
                    decimal_places=(pattern.decimal_places if pattern else 6),
                    pattern_name=(pattern.name if pattern else ""),
                    description=f"Series #{series.pk} Test {slot.position} from PDF.",
                )
                classroom_views._copy_reviewed_questions(exam, paper, included,
                                                        {q.question_number: q.correct_option for q in included},
                                                        created_files, user, plan=plan)
                exam.recalculate_marks()
                slot.exam = exam
                slot.save(update_fields=["exam"])
                founder_audit(user, "FOUNDER_SERIES_TEST_PUBLISHED",
                              f"Published series #{series.pk} slot {slot.position} (free={slot.position <= series.free_test_count}).")
        except (ValueError, ValidationError) as exc:
            for name in created_files:
                private_practice_storage.delete(name)
            detail = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            messages.error(request, detail)
            return redirect("founder:admin_slot_review", series_pk=series_pk, slot_pk=slot_pk, paper_id=paper_id)
        except Exception:
            for name in created_files:
                private_practice_storage.delete(name)
            raise
        messages.success(request, f"Slot {slot.position} test published. "
                         f"{'FREE for all students' if slot.position <= series.free_test_count else 'Paid - requires series access.'}")
        return redirect("founder:admin_series_detail", pk=series.pk)


class AdminSeriesPublishView(FounderRequiredMixin, View):
    """Publish the whole series so students can see it."""
    def post(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk)
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
            ready_slots = series.slots.filter(exam__isnull=False).count()
            if ready_slots == 0:
                messages.error(request, "Add at least one test before publishing.")
            else:
                series.is_active = True
                series.save(update_fields=["is_active"])
                founder_audit(user, "FOUNDER_SERIES_PUBLISHED",
                              f"Published admin series #{series.pk} with {ready_slots} test(s).")
                messages.success(request,
                    f"Series is now live! {ready_slots} test(s) visible. "
                    f"First {series.free_test_count} test(s) FREE, rest require series access.")
        return redirect("founder:admin_series_detail", pk=pk)


# ============================================================================
# PDF-Based Test Creation Flow (Founder → Student)
# ============================================================================

class FounderPDFUploadForm(forms.Form):
    """Upload a PDF for test creation."""
    title = forms.CharField(label="Test name", max_length=200)
    subject = forms.CharField(label="Subject", max_length=150, required=False)
    target_type = forms.ChoiceField(
        label="Exam track",
        choices=[("jee_main", "JEE Main"), ("jee_advanced", "JEE Advanced"), ("neet", "NEET")],
        help_text="Students on this track will see the test.",
    )
    pdf_file = forms.FileField(label="PDF file")


class FounderPDFUploadView(FounderRequiredMixin, View):
    """Upload a PDF and extract questions locally."""
    def get(self, request):
        form = FounderPDFUploadForm()
        return render(request, "founder/pdf_upload.html", context(form=form))

    def post(self, request):
        form = FounderPDFUploadForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    user = lock_founder_for_write(request)
                    upload = data["pdf_file"]
                    paper = QuestionPaperUpload(
                        title=data["title"],
                        category=Category.objects.first() or Category.objects.create(name="General", slug="general"),
                        subject=data.get("subject", ""),
                        target_type=data["target_type"],
                        uploaded_by=user,
                        is_classroom_private=True,
                        private_pdf_file=upload,
                        file_size_bytes=upload.size,
                        total_pages=0,
                        image_first=False,
                        extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL,
                        status=QuestionPaperUpload.ProcessingStatus.PENDING,
                    )
                    paper.save()
            except Exception:
                field = paper.private_pdf_file if paper is not None else None
                if field and getattr(field, "_committed", False):
                    try:
                        field.storage.delete(field.name)
                    except OSError:
                        pass
                raise
            count = PDFQuestionExtractor(paper).extract()
            if count:
                messages.success(request, f"Extracted {count} question(s). Review them before publishing.")
            else:
                messages.warning(request, "No structured questions found. PDF saved; add questions manually.")
            founder_audit(user, "FOUNDER_PDF_UPLOADED", f"Uploaded PDF test #{paper.pk}.")
            return redirect("founder:pdf_review", paper_id=paper.pk)
        return render(request, "founder/pdf_upload.html", context(form=form))


class FounderPDFReviewView(FounderRequiredMixin, View):
    """Review extracted questions and set answer keys."""
    def get(self, request, paper_id):
        paper = get_object_or_404(QuestionPaperUpload, pk=paper_id, uploaded_by=request.user,
                                  is_classroom_private=True, is_student_private=False)
        questions = list(paper.extracted_questions.prefetch_related("figures").order_by("question_number", "id"))
        ensure_review_crops(paper, questions)
        for q in questions:
            decorate_staged_question(q, image_first=paper.image_first, private=True)
            q.practice_error = classroom_views.practice_question_error(q, allow_confirmed_crop_choices=True)
            q.preview_confirmed_key = classroom_views.confirmed_staged_key(q, AnswerStatus.MANUALLY_VERIFIED)
        return render(request, "founder/pdf_review.html",
                      context(paper=paper, questions=questions,
                              total=len(questions),
                              keyed=sum(bool(classroom_views.confirmed_staged_key(q, AnswerStatus.MANUALLY_VERIFIED)) for q in questions)))

    def post(self, request, paper_id):
        paper = get_object_or_404(QuestionPaperUpload, pk=paper_id, uploaded_by=request.user,
                                  is_classroom_private=True, is_student_private=False)
        created_files = []
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                paper = classroom_views._locked_paper(user, paper_id)
                classroom_views._editable(paper)
                included = list(paper.extracted_questions.filter(include_in_practice=True)
                                .prefetch_related("figures").order_by("question_number", "id"))
                # Save answer keys from POST. A numeric item needs a number and
                # a single-choice item needs a letter; a mismatched entry is
                # reported instead of crashing the publish request.
                invalid = []
                for q in included:
                    key_key = f"key_{q.pk}"
                    include_key = f"include_{q.pk}"
                    q.include_in_practice = include_key in request.POST
                    raw = (request.POST.get(key_key) or "").strip()
                    if not raw:
                        continue
                    value = raw.upper()
                    if q.detected_type == ExtractedQuestion.DetectedType.NUMERICAL:
                        try:
                            Decimal(raw.replace(",", ""))
                        except (InvalidOperation, ArithmeticError):
                            invalid.append(f"Question {q.question_number} needs a number.")
                            continue
                        value = raw.replace(",", "")
                    elif value not in {"A", "B", "C", "D", "E"}:
                        invalid.append(f"Question {q.question_number} needs A–E.")
                        continue
                    q.correct_option = value
                    q.answer_status = "manually_verified"
                    q.save(update_fields=["correct_option", "answer_status"])
                if invalid:
                    messages.error(request, " ".join(invalid[:5]) +
                                   (" …" if len(invalid) > 5 else "") +
                                   " Fix these keys and publish again.")
                    return redirect("founder:pdf_review", paper_id=paper_id)
                # Create the exam
                exam = Exam.objects.create(
                    slug=f"pdf-{user.pk}-{paper.pk}-{timezone.now().timestamp()}",
                    title=paper.title,
                    category=paper.category,
                    creator=user,
                    status=Exam.ExamStatus.PUBLISHED,
                    subject=paper.subject,
                    target_exam=paper.target_exam,
                    target_type=paper.target_type,
                    is_free=True,
                    duration_minutes=int(request.POST.get("duration_minutes", 60)),
                    total_marks=Decimal(request.POST.get("total_marks", "100")),
                    passing_percentage=Decimal(request.POST.get("passing_percentage", "40")),
                    shuffle_questions=True,
                    shuffle_options=True,
                    image_first_mode=paper.image_first,
                    strict_exam_mode=False,
                    show_result_immediately=True,
                    allow_review_answers=True,
                    description=f"PDF test created from {paper.title}",
                )
                classroom_views._copy_reviewed_questions(exam, paper, included,
                                                        {q.question_number: q.correct_option for q in included},
                                                        created_files, user)
                exam.recalculate_marks()
                founder_audit(user, "FOUNDER_PDF_PUBLISHED", f"Published PDF test #{exam.pk} from paper #{paper.pk}.")
        except ValueError as exc:
            for name in created_files:
                private_practice_storage.delete(name)
            messages.error(request, str(exc))
            return redirect("founder:pdf_review", paper_id=paper_id)
        except Exception:
            for name in created_files:
                private_practice_storage.delete(name)
            raise
        messages.success(request, "Test published. Students on the matching track can now attempt it.")
        return redirect("founder:pdf_success", exam_id=exam.pk)


class FounderPDFSuccessView(FounderRequiredMixin, View):
    """Confirmation after PDF test publish."""
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id, creator=request.user)
        return render(request, "founder/pdf_success.html",
                      context(exam=exam, track_label=dict(ExamTarget.choices).get(exam.target_type, exam.target_type)))


# ============================================================================
# Retired quick-create flow (kept as safe redirects into the Test Studio)
# ============================================================================

class FounderQuickSeriesCreateView(FounderRequiredMixin, View):
    """Always send the founder to the reviewed Test Studio.

    The historical quick flow produced card content that could never satisfy
    the private-snapshot rules a series needs, so students never saw its tests.
    The URL stays valid but no new un-reviewable content can be created.
    """
    def get(self, request):
        messages.info(request, "Series and their cards are managed in the Test Studio, "
                               "where every test is reviewed and can be run before publishing.")
        return redirect("founder:admin_series_create")

    def post(self, request):
        return self.get(request)


class FounderQuickSeriesDetailView(FounderRequiredMixin, View):
    def get(self, request, pk):
        return redirect("founder:admin_series_detail", pk=pk)


class FounderQuickTestSetupView(FounderRequiredMixin, View):
    def get(self, request, series_pk, slot_pk):
        slot = get_object_or_404(SeriesSlot, pk=slot_pk, series_id=series_pk)
        if slot.exam_id:
            messages.info(request, "Use the Test Studio to change this published test.")
            return redirect("founder:admin_series_detail", pk=series_pk)
        return redirect("founder:admin_slot_pdf_upload", series_pk=series_pk, slot_pk=slot_pk)

    def post(self, request, series_pk, slot_pk):
        return self.get(request, series_pk, slot_pk)


class FounderQuickQuestionAddView(FounderRequiredMixin, View):
    def get(self, request, series_pk, slot_pk):
        messages.info(request, "Questions come from the reviewed PDF source of each card.")
        return redirect("founder:admin_series_detail", pk=series_pk)

    def post(self, request, series_pk, slot_pk):
        return self.get(request, series_pk, slot_pk)


class FounderQuickPublishView(FounderRequiredMixin, View):
    def post(self, request, pk):
        return redirect("founder:admin_series_detail", pk=pk)


class FounderPaperSolutionsView(FounderRequiredMixin, View):
    """Attach a separate solutions PDF and review the cuts taken from it.

    A printed solution is full of stacked maths, so what students see is the
    exact region of the solutions PDF — the same idea as the question crops —
    and not a lossy transcription. The founder reviews each cut, may add an
    optional caption, and nothing reaches a published test from here.
    """

    template_name = "founder/paper_solutions.html"

    def _context(self, request, paper, last=None, rows=None, unmatched=None):
        slot = SeriesSlot.objects.filter(source_paper=paper).select_related("series").first()
        last = last or paper.solution_uploads.first()
        if rows is None:
            blocks = solution_service.blocks_from_record(last.parsed, last.segments) if last else {}
            rows, unmatched = solution_rows(paper, blocks)
        return context(slot=slot, paper=paper, last=last, rows=rows, unmatched=unmatched,
                       already_published=bool(slot and slot.exam_id),
                       back_url=(reverse("founder:paper_review", args=[paper.pk]) if slot else
                                 reverse("founder:series")))

    def get(self, request, pk):
        paper = _owned_private_paper(request.user, pk=pk)
        return render(request, self.template_name, self._context(request, paper))

    def post(self, request, pk):
        from apps.questions.models import SolutionUpload

        paper = _owned_private_paper(request.user, pk=pk)
        upload = request.FILES.get("solutions_pdf")
        if not upload:
            messages.error(request, "Choose a solutions PDF first.")
            return redirect("founder:paper_solutions", pk=paper.pk)
        data = upload.read()
        report = {}
        try:
            blocks, pages = solution_service.extract_blocks(data, report=report)
        except solution_service.SolutionExtractionError as error:
            messages.error(request, str(error))
            return redirect("founder:paper_solutions", pk=paper.pk)
        except Exception:
            messages.error(request, "That PDF could not be read. Nothing was changed.")
            return redirect("founder:paper_solutions", pk=paper.pk)
        rows, unmatched = solution_rows(paper, blocks)
        cut_count = sum(1 for block in blocks.values() if block.segments)
        matched = sum(1 for row in rows if row["has_crop"])
        with transaction.atomic():
            user = lock_founder_for_write(request)
            record = SolutionUpload(paper=paper, uploaded_by=user,
                                    parsed={str(number): block.text for number, block in blocks.items()},
                                    segments={str(number): block.as_segments_json() for number, block in blocks.items()},
                                    matched=matched)
            record.file.save(upload.name or "solutions.pdf", ContentFile(data), save=False)
            record.save()
            founder_audit(user, "FOUNDER_SOLUTIONS_UPLOADED",
                          f"Cut {cut_count} solution(s) from {pages} page(s) for paper #{paper.pk}.")
        duplicates = report.get("duplicates") or []
        if duplicates:
            shown = ", ".join(str(number) for number in duplicates[:8])
            messages.warning(request, f"Question number(s) {shown} appear more than once in this PDF. The first "
                                      "cut was used; check those rows before applying.")
        if not matched:
            messages.warning(request, f"Read {len(blocks)} solution(s), but none match the question numbers on "
                                      "this paper. Check the numbering in the solutions PDF.")
        else:
            messages.success(request, f"Found {cut_count} solution(s) in {pages} page(s); {matched} match this "
                                      "paper. Check each picture below, then apply.")
        return render(request, self.template_name, self._context(request, paper, last=record,
                                                                 rows=rows, unmatched=unmatched))


class FounderSolutionCropView(FounderRequiredMixin, View):
    """Stream one reviewed solution cut from the founder's own solutions PDF."""

    def get(self, request, pk, number):
        paper = _owned_private_paper(request.user, pk=pk)
        record = paper.solution_uploads.first()
        if record is None:
            raise Http404("Upload a solutions PDF first.")
        try:
            segments = (record.segments or {}).get(str(int(number)), [])
        except (TypeError, ValueError):
            raise Http404() from None
        if not segments:
            raise Http404("No cut was saved for this question.")
        try:
            with record.file.open("rb") as handle:
                data = handle.read()
        except (FileNotFoundError, OSError):
            raise Http404("The solutions PDF is no longer stored.") from None
        try:
            png = solution_service.render_crop(data, segments)
        except Exception:
            raise Http404("This cut could not be rendered.") from None
        if not png:
            raise Http404("This cut is empty.")
        response = HttpResponse(png, content_type="image/png")
        response["Cache-Control"] = "private, max-age=300"
        return response


class FounderPaperSolutionsApplyView(FounderRequiredMixin, View):
    """Save the reviewed cuts and optional captions on the staged questions."""

    def post(self, request, pk):
        paper = _owned_private_paper(request.user, pk=pk)
        entries = []
        staged = list(paper.extracted_questions.filter(include_in_practice=True))
        for question in staged:
            key = f"solution_{question.pk}"
            if key in request.POST:
                entries.append((question.pk, request.POST.get(key, "")))
        overwrite = request.POST.get("overwrite") == "yes"
        update_live = request.POST.get("update_live") == "yes"
        record = paper.solution_uploads.first()
        blocks = solution_service.blocks_from_record(record.parsed, record.segments) if record else {}
        crops, render_failed = {}, 0
        if blocks:
            try:
                with record.file.open("rb") as handle:
                    data = handle.read()
            except (FileNotFoundError, OSError):
                data = b""
            if data:
                for question in staged:
                    block = blocks.get(question.question_number)
                    if not block or not block.segments:
                        continue
                    try:
                        png = solution_service.render_crop(data, block.segments)
                    except Exception:
                        png = b""
                    if png:
                        crops[question.pk] = png
                    else:
                        render_failed += 1
        live_result = None
        slot = SeriesSlot.objects.filter(source_paper=paper).select_related("exam").first() if update_live else None
        with transaction.atomic():
            user = lock_founder_for_write(request)
            result = solution_service.apply_solutions(paper, entries, crops, overwrite=overwrite)
            if slot and slot.exam_id:
                live_result = solution_service.attach_to_published(slot.exam, paper, overwrite=overwrite)
            if record:
                record.applied = result["crops"] + result["updated"]
                record.applied_at = timezone.now()
                record.save(update_fields=["applied", "applied_at"])
            founder_audit(user, "FOUNDER_SOLUTIONS_APPLIED",
                          f"Saved {result['crops']} solution image(s) and {result['updated']} caption(s) "
                          f"on paper #{paper.pk}"
                          + (f", cleared {result['cleared']} stale caption(s)." if result["cleared"] else "")
                          + (f", skipped {result['skipped']} that already existed." if result["skipped"] else "."))
        if result["crops"]:
            messages.success(request, f"Saved {result['crops']} solution image(s). They reach students only "
                                      "when the test is published.")
        if result["updated"]:
            messages.success(request, f"Saved {result['updated']} caption(s) to show under the solution.")
        if result["skipped"]:
            messages.warning(request, f"{result['skipped']} question(s) already had a solution saved and were "
                                      "kept. Tick the replace box to overwrite them.")
        if update_live and not (slot and slot.exam_id):
            messages.warning(request, "This paper has no published test to update.")
        if live_result and (live_result["images"] or live_result["captions"]):
            messages.success(request, f"Updated the published test: {live_result['images']} solution image(s) "
                                      f"and {live_result['captions']} caption(s). Students see them immediately.")
        if result["cleared"]:
            messages.success(request, f"Removed {result['cleared']} stale caption(s) — the picture is the "
                                      "solution now.")
        if render_failed:
            messages.warning(request, f"{render_failed} solution cut(s) could not be rendered and were skipped. "
                                      "The rest were saved.")
        if not result["crops"] and not result["updated"] and not result["skipped"]:
            messages.info(request, "Nothing changed — upload a solutions PDF first or write a caption.")
        return redirect("founder:paper_review", pk=paper.pk)
