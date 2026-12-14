"""Founder "Test Studio": the single control centre for admin test series.

A series is a set of numbered slots. Each slot is either empty, holds a private
source PDF awaiting review, or holds a published test. The founder keeps full
control over every slot at every stage: upload or replace a source, review the
extracted questions and answer keys, publish, rename/re-time, open or close,
preview the paper with its keys, run the test as a private trial attempt, read
the results of real candidates, or detach a wrongly created test.

Access rules:
* every view requires an unlocked founder step-up session;
* every write re-checks the founder while holding the account lock;
* a slot is only ever addressed through its own series (no cross-series IDs);
* source PDFs and question assets stay in private storage;
* paid-series content can never be replaced after publication.
"""
import logging
import random
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from apps.core.exam_targets import ExamTarget, ExamTrack, track_for_target
from apps.exams.models import Exam, ExamAttempt, ExamQuestion, ExamResponse, SeriesSlot, TestSeries
from apps.exams.series import (series_content_complete, series_keys_confirmed, series_on_sale,
                               slot_content_ready, slot_is_free)
from apps.exams.syllabus import (attach_syllabus, clear_syllabus, syllabus_response)
from apps.payments.models import PackCheckout, PackPayment
from apps.questions import classroom_views
from apps.questions.classroom_forms import ClassroomPaperUploadForm
from apps.questions.extractor import PDFQuestionExtractor
from apps.questions.models import ExtractedQuestion, Question, QuestionFigure, QuestionPaperUpload
from apps.questions.practice_views import _private_file_response
from .founder_metrics import CAPTURED
from .founder_security import FounderRequiredMixin, founder_audit, lock_founder_for_write
from .founder_series import FounderPaperReviewView

logger = logging.getLogger(__name__)

PUBLISHED = Exam.ExamStatus.PUBLISHED
DRAFT = Exam.ExamStatus.DRAFT


def context(**values):
    return {"section": "admin", "now": timezone.now(), **values}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _series_or_404(pk):
    return get_object_or_404(TestSeries, pk=pk)


def _slot_or_404(series, slot_pk):
    return get_object_or_404(
        SeriesSlot.objects.select_related("series", "exam", "source_paper"),
        pk=slot_pk, series=series,
    )


def _series_has_records(series):
    """True once a series carries money or candidate work that must be kept."""
    return (PackCheckout.objects.filter(series=series).exists()
            or ExamAttempt.objects.filter(exam__series_slot__series=series, is_preview=False).exists())


def _series_has_checkouts(series):
    return PackCheckout.objects.filter(series=series).exists()


def _optional_panel(builder, fallback, label):
    """Side panels must never stop a founder from uploading a paper.

    The upload form is the door to the whole series workflow; a broken review
    row, a lost file or a storage error in an unrelated panel may at worst
    hide that panel, never turn the page into a 500.
    """
    try:
        return builder()
    except Exception:  # noqa: BLE001 - the page is more important than the panel
        logger.exception("Founder slot page: %s panel failed", label)
        return fallback


def _series_paid_buyers(series):
    """Students who actually paid for this series.

    A checkout row is created as soon as somebody opens the payment window, so
    an abandoned or failed attempt is not a sale. Only captured payments mean a
    student is relying on the papers already published.
    """
    return (PackPayment.objects.filter(checkout__series=series, status__in=CAPTURED)
            .values("checkout__user_id").distinct().count())


def _real_attempts(exam):
    return ExamAttempt.objects.filter(exam=exam, is_preview=False)


def _sync_slot_pricing(series):
    """Keep each test's legacy ``is_free`` flag aligned with its slot position."""
    for slot in series.slots.select_related("exam"):
        if slot.exam_id:
            expected = slot_is_free(slot)
            if slot.exam.is_free != expected:
                Exam.objects.filter(pk=slot.exam_id).update(is_free=expected)


def _resize_slots(series, expected_tests):
    """Create missing slots and drop only trailing slots that hold no work."""
    existing = {slot.position: slot for slot in series.slots.all()}
    if expected_tests < series.expected_tests:
        removable = [slot for position, slot in existing.items() if position > expected_tests]
        if any(slot.exam_id or slot.source_paper_id for slot in removable):
            raise ValidationError(
                "Remove or review the PDF/test in the last slots before reducing the number of tests."
            )
        for slot in removable:
            slot.delete()
    SeriesSlot.objects.bulk_create([
        SeriesSlot(series=series, position=position)
        for position in range(1, expected_tests + 1) if position not in existing
    ])


def _delete_uploaded_file(field):
    if field and getattr(field, "_committed", False):
        try:
            field.storage.delete(field.name)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------

class SeriesStudioForm(forms.Form):
    """Create or edit a series without ever exposing internal paise units."""

    RELEASE_CHOICES = [
        (TestSeries.ReleaseMode.INCREMENTAL, "Publish each reviewed test as soon as it is ready"),
        (TestSeries.ReleaseMode.TOGETHER, "Publish only when every test is ready"),
    ]

    title = forms.CharField(label="Series name", max_length=120)
    track = forms.ChoiceField(label="Exam track", choices=ExamTrack.choices)
    subject = forms.CharField(label="Subject / chapter", max_length=150, required=False)
    description = forms.CharField(label="Description shown to students", required=False, max_length=2000,
                                  widget=forms.Textarea(attrs={"rows": 3}))
    expected_tests = forms.IntegerField(label="Number of test slots", min_value=1, max_value=500, initial=16,
                                        help_text="1–500 numbered cards. An empty slot is not a test and is hidden from students.")
    free_test_count = forms.IntegerField(label="Free tests (first N)", min_value=0, max_value=500, initial=1,
                                         help_text="Slot 1 is free for everyone. Slots beyond this number need series access.")
    price = forms.DecimalField(label="Series price (₹)", min_value=Decimal("0"), max_value=Decimal("1000000"),
                               decimal_places=2, max_digits=9, initial=Decimal("299.00"),
                               help_text="Price for full series access. Enter 0 to make the whole series free.")
    release_mode = forms.ChoiceField(label="Publishing policy", choices=RELEASE_CHOICES,
                                     initial=TestSeries.ReleaseMode.INCREMENTAL)
    # One syllabus per series, chosen when the series is created. A student opens
    # it from the series page before the first test; nothing about the topics is
    # hidden until after payment.
    syllabus_pdf = forms.FileField(
        label="Syllabus PDF (one per series)", required=False,
        help_text="Students see this on the series page and can download it before the first test. "
                  "PDF only, up to 20 MB.")

    def __init__(self, *args, series=None, **kwargs):
        self.series = series
        super().__init__(*args, **kwargs)
        if series:
            self.fields["track"].disabled = True
            # A disabled field takes its value from the form's initial data,
            # so an existing series always keeps its original track.
            self.initial["track"] = series.track
            if series.release_mode == TestSeries.ReleaseMode.LEGACY:
                # Never silently convert an original JEE/NEET product to the
                # newer per-test sale policy just because settings were saved.
                self.fields["release_mode"].choices = [
                    (TestSeries.ReleaseMode.LEGACY, "Keep the original JEE/NEET policy"),
                    *self.RELEASE_CHOICES,
                ]
            if not self.is_bound:
                self.initial.update(
                    title=series.title, track=series.track, subject=series.subject,
                    description=series.description, expected_tests=series.expected_tests,
                    free_test_count=series.free_test_count,
                    price=(Decimal(series.price_paise) / 100).quantize(Decimal("0.01")),
                    release_mode=series.release_mode,
                )

    def clean(self):
        data = super().clean()
        expected, free = data.get("expected_tests"), data.get("free_test_count")
        if expected is not None and free is not None and free > expected:
            self.add_error("free_test_count", "Free tests cannot exceed the number of test slots.")
        return data

    def cleaned_price_paise(self):
        return int((self.cleaned_data["price"] or 0) * 100)


class SlotExamSettingsForm(forms.ModelForm):
    """Edit one published test without touching its questions or snapshots."""

    class Meta:
        model = Exam
        fields = ["title", "subject", "duration_minutes", "passing_percentage",
                  "shuffle_questions", "shuffle_options", "show_result_immediately",
                  "allow_review_answers", "strict_exam_mode"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["duration_minutes"].min_value = 1
        self.fields["duration_minutes"].max_value = 1440
        self.fields["passing_percentage"].min_value = 0
        self.fields["passing_percentage"].max_value = 100
        self.fields["allow_review_answers"].label = "Release answer keys and explanations"
        self.fields["show_result_immediately"].label = "Show the score immediately after submitting"
        self.fields["shuffle_questions"].label = "Shuffle question order for each candidate"
        self.fields["shuffle_options"].label = "Shuffle option order (text-only questions)"


# ---------------------------------------------------------------------------
# Series catalogue and lifecycle
# ---------------------------------------------------------------------------

class AdminSeriesManagementView(FounderRequiredMixin, View):
    """Every series with the numbers a founder actually needs."""

    def get(self, request):
        series_list = list(TestSeries.objects.annotate(
            slot_total=Count("slots", distinct=True),
            assigned=Count("slots", filter=Q(slots__exam__isnull=False), distinct=True),
        ).order_by("-pk"))
        for series in series_list:
            attempts = ExamAttempt.objects.filter(exam__series_slot__series=series,
                                                  classroom_session__isnull=True, is_preview=False)
            series.attempt_count = attempts.count()
            series.candidate_count = attempts.values("student_id").distinct().count()
            series.buyer_count = PackPayment.objects.filter(
                checkout__series=series, status__in=CAPTURED).values("checkout__user_id").distinct().count()
            series.revenue_paise = PackPayment.objects.filter(
                checkout__series=series, status__in=CAPTURED).aggregate(total=Sum("amount_paise"))["total"] or 0
        return render(request, "founder/series_management.html",
                      context(series_list=series_list,
                              totals={
                                  "series": len(series_list),
                                  "slots": sum(s.slot_total for s in series_list),
                                  "tests": sum(s.assigned for s in series_list),
                                  "buyers": sum(s.buyer_count for s in series_list),
                                  "revenue_rupees": f"{sum(s.revenue_paise for s in series_list) / 100:.2f}",
                              }))


class AdminSeriesCreateView(FounderRequiredMixin, View):
    def get(self, request):
        return render(request, "founder/admin_series_create.html",
                      context(form=SeriesStudioForm(), creating=True))

    def post(self, request):
        form = SeriesStudioForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, "founder/admin_series_create.html",
                          context(form=form, creating=True))
        data = form.cleaned_data
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = TestSeries(
                    title=data["title"], track=data["track"], subject=data["subject"],
                    description=data["description"], expected_tests=data["expected_tests"],
                    free_test_count=data["free_test_count"], price_paise=form.cleaned_price_paise(),
                    release_mode=data["release_mode"], is_active=False,
                )
                series.full_clean()
                series.save()
                SeriesSlot.objects.bulk_create([
                    SeriesSlot(series=series, position=position)
                    for position in range(1, data["expected_tests"] + 1)
                ])
                if data.get("syllabus_pdf"):
                    attach_syllabus(series, data["syllabus_pdf"])
                founder_audit(user, "FOUNDER_SERIES_CREATED",
                              f"Created admin series #{series.pk} with {data['expected_tests']} slots.")
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
            return render(request, "founder/admin_series_create.html",
                          context(form=form, creating=True))
        except IntegrityError:
            form.add_error(None, "A series with those settings already exists. Check the numbers and try again.")
            return render(request, "founder/admin_series_create.html",
                          context(form=form, creating=True))
        messages.success(
            request,
            f"Series created with {series.expected_tests} test cards. Upload a PDF for each test, "
            f"review the keys, then publish.")
        return redirect("founder:admin_series_detail", pk=series.pk)


class AdminSeriesEditView(FounderRequiredMixin, View):
    def get(self, request, pk):
        series = _series_or_404(pk)
        return render(request, "founder/admin_series_create.html",
                      context(form=SeriesStudioForm(series=series), series=series, creating=False))

    def post(self, request, pk):
        series = _series_or_404(pk)
        form = SeriesStudioForm(request.POST, request.FILES, series=series)
        if not form.is_valid():
            return render(request, "founder/admin_series_create.html",
                          context(form=form, series=series, creating=False))
        data = form.cleaned_data
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                locked = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
                if data["expected_tests"] < locked.expected_tests and _series_has_records(locked):
                    raise ValidationError(
                        "This series already has candidates or purchases. The promised number of tests cannot be reduced.")
                if (locked.is_active and data["release_mode"] == TestSeries.ReleaseMode.TOGETHER
                        and not series_content_complete(locked)):
                    raise ValidationError(
                        "Every test must be published and keyed before switching this live series to all-at-once release.")
                if data["expected_tests"] > locked.expected_tests and _series_has_checkouts(locked):
                    raise ValidationError(
                        "Adding new tests after a purchase needs a separate series; existing buyers are protected.")
                _resize_slots(locked, data["expected_tests"])
                for field in ("title", "subject", "description", "expected_tests",
                              "free_test_count", "release_mode"):
                    setattr(locked, field, data[field])
                locked.price_paise = form.cleaned_price_paise()
                locked.full_clean()
                locked.save()
                _sync_slot_pricing(locked)
                if data.get("syllabus_pdf"):
                    attach_syllabus(locked, data["syllabus_pdf"])
                founder_audit(user, "FOUNDER_SERIES_UPDATED",
                              f"Updated admin series #{locked.pk} settings and slot count.")
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
            return render(request, "founder/admin_series_create.html",
                          context(form=form, series=series, creating=False))
        messages.success(request, "Series settings saved. Existing tests, keys and results were not changed.")
        return redirect("founder:admin_series_detail", pk=series.pk)


class AdminSeriesPublishView(FounderRequiredMixin, View):
    """Publish (make visible) or hide a series; nothing is ever deleted here."""

    def post(self, request, pk):
        action = request.POST.get("action", "publish")
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
            if action == "publish":
                assigned = series.slots.filter(exam__isnull=False).count()
                if not assigned:
                    messages.error(request, "Publish at least one test before publishing the series.")
                elif (series.release_mode == TestSeries.ReleaseMode.TOGETHER
                      and not series_content_complete(series)):
                    messages.error(request, "This policy publishes all tests together; finish every test first.")
                else:
                    series.is_active = True
                    series.save(update_fields=["is_active"])
                    founder_audit(user, "FOUNDER_SERIES_PUBLISHED",
                                  f"Published admin series #{series.pk} with {assigned} test(s).")
                    messages.success(
                        request,
                        f"Series is live. First {series.free_test_count} test(s) are free; "
                        f"the rest need series access.")
            elif action == "unpublish":
                series.is_active = False
                series.save(update_fields=["is_active"])
                founder_audit(user, "FOUNDER_SERIES_HIDDEN", f"Hid admin series #{series.pk} from students.")
                messages.success(
                    request,
                    "Series hidden from students. Existing purchases, tests and results are kept.")
            else:
                raise Http404()
        return redirect("founder:admin_series_detail", pk=pk)


class AdminSeriesDeleteView(FounderRequiredMixin, View):
    """Delete only an empty draft. Anything holding work must be kept."""

    def post(self, request, pk):
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
            slots = list(series.slots.select_related("source_paper", "exam"))
            if _series_has_records(series) or series.is_active:
                messages.error(request, "A published series, or one with candidates/purchases, cannot be deleted. Hide it instead.")
                return redirect("founder:admin_series_detail", pk=pk)
            if any(slot.exam_id for slot in slots):
                messages.error(request, "Detach the published tests from their slots before deleting this series.")
                return redirect("founder:admin_series_detail", pk=pk)
            for slot in slots:
                slot.delete()
            series.delete()
            founder_audit(user, "FOUNDER_SERIES_DELETED", f"Deleted empty admin series #{pk}.")
        messages.success(request, "Draft series deleted. Uploaded source PDFs were kept for reuse.")
        return redirect("founder:admin_series")


# ---------------------------------------------------------------------------
# Series detail
# ---------------------------------------------------------------------------

class AdminSeriesDetailView(FounderRequiredMixin, View):
    def get(self, request, pk):
        series = _series_or_404(pk)
        slots = list(series.slots.select_related("series", "exam", "source_paper").order_by("position"))
        # Solutions can be attached to a card at any time — before or after it is
        # published — so every card shows how much is already covered.
        staged_solutions: dict[int, dict] = {}
        paper_ids = {slot.source_paper_id for slot in slots if slot.source_paper_id}
        if paper_ids:
            counted = (ExtractedQuestion.objects
                       .filter(paper_id__in=paper_ids, include_in_practice=True)
                       .exclude(status=ExtractedQuestion.Status.REJECTED)
                       .values("paper_id")
                       .annotate(total=Count("id"),
                                 with_solution=Count("id", filter=~Q(solution_image=""))))
            staged_solutions = {row["paper_id"]: row for row in counted}
        live_solutions: dict[int, int] = {}
        exam_ids = {slot.exam_id for slot in slots if slot.exam_id}
        if exam_ids:
            counted = (ExamQuestion.objects.filter(exam_id__in=exam_ids)
                       .exclude(question__solution_image="")
                       .values("exam_id").annotate(count=Count("id")))
            live_solutions = {row["exam_id"]: row["count"] for row in counted}
        rows = []
        total_questions = 0
        for slot in slots:
            exam = slot.exam
            ready = bool(exam and slot_content_ready(slot))
            keyed = bool(exam and series_keys_confirmed(exam))
            question_count = exam.exam_questions.count() if exam else 0
            total_questions += question_count
            rows.append({
                "slot": slot,
                "exam": exam,
                "has_exam": bool(exam),
                "has_paper": bool(slot.source_paper_id),
                "is_free_slot": slot_is_free(slot),
                "ready": ready,
                "keyed": keyed,
                "is_open": bool(exam and exam.status == PUBLISHED),
                "question_count": question_count,
                "attempt_count": _real_attempts(exam).count() if exam else 0,
                "preview": (ExamAttempt.objects.filter(
                    exam=exam, student=request.user, is_preview=True,
                    status=ExamAttempt.AttemptStatus.IN_PROGRESS).first() if exam else None),
                "paper_status": slot.source_paper.status if slot.source_paper_id else "",
                "solution_count": staged_solutions.get(slot.source_paper_id, {}).get("with_solution", 0),
                "solution_total": staged_solutions.get(slot.source_paper_id, {}).get("total", 0),
                "live_solution_count": live_solutions.get(slot.exam_id, 0),
                # The solutions page is scoped to the founder who owns the
                # private paper, so only offer the link when that is this user.
                "can_manage_solutions": bool(
                    slot.source_paper_id and slot.source_paper.is_classroom_private
                    and slot.source_paper.uploaded_by_id == request.user.pk),
            })
        attempts = ExamAttempt.objects.filter(exam__series_slot__series=series,
                                             classroom_session__isnull=True, is_preview=False)
        purchases = PackPayment.objects.filter(checkout__series=series, status__in=CAPTURED)
        missing_solutions = [row for row in rows
                             if row["has_exam"] and row["can_manage_solutions"]
                             and row["solution_total"] and not row["solution_count"]]
        return render(request, "founder/admin_series_detail.html", context(
            series=series, rows=rows, missing_solutions=missing_solutions,
            assigned=sum(row["has_exam"] for row in rows),
            ready_count=sum(row["ready"] and row["keyed"] for row in rows),
            total_questions=total_questions,
            complete=series_content_complete(series),
            on_sale=series_on_sale(series),
            attempt_count=attempts.count(),
            candidate_count=attempts.values("student_id").distinct().count(),
            buyer_count=purchases.values("checkout__user_id").distinct().count(),
            revenue_paise=purchases.aggregate(total=Sum("amount_paise"))["total"] or 0,
            revenue_rupees=f"{(purchases.aggregate(total=Sum('amount_paise'))['total'] or 0) / 100:.2f}",
        ))


class AdminSeriesSyllabusView(FounderRequiredMixin, View):
    """Read, replace or remove the one syllabus PDF of a series.

    The student-facing link points at `exams:series_syllabus`, which requires a
    student login; this route lets the founder check the same file from the
    studio (including before the series is published) and manage it later.
    """

    def get(self, request, pk):
        return syllabus_response(_series_or_404(pk), download=request.GET.get("download") == "1")

    def post(self, request, pk):
        action = request.POST.get("action", "upload")
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
                if action == "remove":
                    if clear_syllabus(series):
                        founder_audit(user, "FOUNDER_SERIES_SYLLABUS_REMOVED",
                                      f"Removed the syllabus PDF of series #{series.pk}.")
                        messages.success(request, "Syllabus PDF removed. Students no longer see it.")
                    else:
                        messages.info(request, "This series has no syllabus PDF attached.")
                else:
                    upload = request.FILES.get("syllabus_pdf")
                    if not upload:
                        messages.error(request, "Choose a PDF file first, then save.")
                    else:
                        attach_syllabus(series, upload)
                        founder_audit(
                            user, "FOUNDER_SERIES_SYLLABUS_ATTACHED",
                            f"Attached a {series.syllabus_pages}-page syllabus to series #{series.pk}.")
                        messages.success(
                            request,
                            f"Syllabus attached ({series.syllabus_pages} page"
                            f"{'' if series.syllabus_pages == 1 else 's'}, "
                            f"{series.syllabus_size_label}). Students can open and download it "
                            f"from the series page.")
        except ValidationError as exc:
            messages.error(request, "Syllabus was not saved: " + "; ".join(exc.messages))
        return redirect("founder:admin_series_detail", pk=pk)


# ---------------------------------------------------------------------------
# Slot: source PDF, review, settings, lifecycle
# ---------------------------------------------------------------------------

class AdminSlotPDFUploadView(FounderRequiredMixin, View):
    """Upload (or, before publication, replace) the private source for a slot."""

    def _slot(self, series_pk, slot_pk):
        series = _series_or_404(series_pk)
        return series, _slot_or_404(series, slot_pk)

    def get(self, request, series_pk, slot_pk):
        series, slot = self._slot(series_pk, slot_pk)
        if slot.exam_id and request.GET.get("replace") != "1":
            messages.info(request, "This card already has a published test. "
                                   "Use Replace PDF if you need a different paper.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        form = ClassroomPaperUploadForm(user=request.user, initial={
            "title": (slot.source_paper.title if slot.source_paper_id
                      else f"{series.title} - Test {slot.position}"),
            "subject": (slot.source_paper.subject if slot.source_paper_id else series.subject),
            "target_type": "neet" if series.track == ExamTrack.NEET else "jee_main",
            "image_first": True,
        })
        return render(request, "founder/admin_slot_pdf_upload.html",
                      context(series=series, slot=slot, form=form,
                              replacing=bool(slot.source_paper_id or slot.exam_id),
                              paid_buyers=_optional_panel(
                                  lambda: _series_paid_buyers(series), 0, "paid buyers"),
                              attachable=_optional_panel(
                                  lambda: eligible_attach_exams(request.user, series), [],
                                  "reviewed tests to attach")))

    def post(self, request, series_pk, slot_pk):
        series, slot = self._slot(series_pk, slot_pk)
        replace = request.POST.get("replace") == "1" or request.GET.get("replace") == "1"
        if slot.exam_id and not replace:
            messages.error(request, "This card already has a published test. "
                                    "Use Replace PDF and confirm to swap the source.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        form = ClassroomPaperUploadForm(request.POST, request.FILES, user=request.user)
        if form.is_valid() and track_for_target(form.cleaned_data["target_type"]) != series.track:
            form.add_error("target_type", "The paper's target must match this series' exam track.")
        if not form.is_valid():
            return render(request, "founder/admin_slot_pdf_upload.html",
                          context(series=series, slot=slot, form=form,
                                  replacing=bool(slot.source_paper_id or slot.exam_id),
                                  paid_buyers=_series_paid_buyers(series),
                                  attachable=eligible_attach_exams(request.user, series)))
        data = form.cleaned_data
        paper = None
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
                # of=("self",) is not cosmetic: source_paper is nullable, so
                # select_related() turns the query into a LEFT OUTER JOIN and
                # PostgreSQL refuses "FOR UPDATE" on the nullable side. SQLite
                # (the local test database) accepts it, which is how this
                # reached production once already.
                slot = get_object_or_404(
                    SeriesSlot.objects.select_for_update(of=("self",))
                    .select_related("source_paper"),
                    pk=slot_pk, series=series)
                if slot.exam_id:
                    # Replacing a published test is allowed only while nobody
                    # can be harmed by it: no candidate attempt exists on this
                    # paper. Paid buyers of the series are asked to confirm, but
                    # they never block a swap on a test nobody has attempted,
                    # because no score, result or payment depends on it yet.
                    if not replace:
                        messages.error(request, "This card already has a published test. "
                                                "Confirm replacement to swap the source.")
                        return redirect("founder:admin_series_detail", pk=series.pk)
                    exam = Exam.objects.select_for_update().get(pk=slot.exam_id)
                    if _real_attempts(exam).exists():
                        messages.error(request, "Students have already attempted this test, so its "
                                                "paper cannot be replaced. Add the new questions as a "
                                                "separate card instead.")
                        return redirect("founder:admin_series_detail", pk=series.pk)
                    paid_buyers = _series_paid_buyers(series)
                    if paid_buyers and request.POST.get("confirm_paid_swap") != "1":
                        messages.error(
                            request,
                            f"{paid_buyers} student{'' if paid_buyers == 1 else 's'} already paid for this "
                            "series. Nobody has attempted this test, so its paper can still be replaced: "
                            "tick the confirmation box on the replace page and upload again.")
                        return redirect(
                            reverse("founder:admin_slot_pdf_upload",
                                    args=[series.pk, slot.pk]) + "?replace=1")
                    exam.status = DRAFT
                    exam.is_free = True
                    exam.save(update_fields=["status", "is_free"])
                    slot.exam = None
                    slot.save(update_fields=["exam"])
                    founder_audit(user, "FOUNDER_SERIES_TEST_REPLACED",
                                  f"Took test #{exam.pk} off series #{series.pk} slot {slot.position} "
                                  "to replace its paper; the old test is kept as a draft."
                                  + (f" {paid_buyers} paid student(s) keep their series access."
                                     if paid_buyers else ""))
                if slot.source_paper_id and not replace:
                    messages.error(request, "This slot already has a source PDF. Confirm replacement to swap it.")
                    return redirect("founder:admin_series_detail", pk=series.pk)
                if track_for_target(data["target_type"]) != series.track:
                    raise PermissionDenied()
                paper = QuestionPaperUpload(
                    title=data["title"], category=data.get("category") or classroom_views._classroom_category(),
                    subject=data["subject"], target_type=data["target_type"], uploaded_by=user,
                    is_classroom_private=True, private_pdf_file=data["pdf_file"],
                    file_size_bytes=data["pdf_file"].size, total_pages=form.pdf_page_count,
                    image_first=data["image_first"],
                    extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL,
                )
                paper.save()
                if slot.source_paper_id:
                    slot.source_paper_id = None
                    slot.save(update_fields=["source_paper"])
                slot.source_paper = paper
                slot.save(update_fields=["source_paper"])
                founder_audit(user, "FOUNDER_SERIES_PDF_UPLOADED",
                              f"Uploaded source PDF for series #{series.pk} slot {slot.position}.")
        except Exception:
            _delete_uploaded_file(paper.private_pdf_file if paper is not None else None)
            raise
        # Extraction is minutes of CPU, never a request. Running it here made
        # gunicorn kill the worker at the 60 second timeout, so the founder saw
        # "Internal Server Error" while the PDF sat safely on disk. Queue it and
        # answer immediately; the review page shows the live status.
        from apps.questions.tasks import extract_founder_series_paper

        try:
            extract_founder_series_paper.delay(paper.pk)
            messages.success(request, f"PDF saved for test {slot.position}. Extraction is running "
                                      "in the background — this page shows when questions appear.")
        except Exception:
            # No broker (or no worker): fall back to extracting right now so the
            # upload still completes, and say so honestly.
            logger.exception("Series %s slot %s: could not queue extraction, running inline",
                             series.pk, slot.pk)
            try:
                count = PDFQuestionExtractor(paper).extract()
            except Exception:
                count = 0
                messages.error(request, "The PDF was saved, but automatic extraction failed. "
                                        "Open the source and add questions manually.")
            if count:
                messages.success(request, f"Extracted {count} question(s) for test {slot.position}. "
                                          "Check every question and key before publishing.")
            elif paper.status != QuestionPaperUpload.ProcessingStatus.FAILED:
                messages.warning(request, "No structured questions were found. The PDF is saved; "
                                          "review it or add questions manually.")
        return redirect("founder:admin_slot_review", series_pk=series.pk, slot_pk=slot.pk, paper_id=paper.pk)


def eligible_attach_exams(founder, series):
    """Reviewed, privately stored tests that can still be placed on a card.

    One unreadable paper must not hide the list (or the page): a test whose
    private assets cannot be checked is simply not offered.
    """
    from apps.exams.series import series_content_is_private
    targets = [target for target in ExamTarget.values if track_for_target(target) == series.track]
    candidates = (Exam.objects.filter(creator_id=founder.pk, is_private_practice=False,
                                     is_classroom_only=False, target_type__in=targets,
                                     series_slot__isnull=True, exam_questions__isnull=False)
                  .distinct().order_by("-created_at"))
    safe = []
    for exam in candidates:
        try:
            if series_content_is_private(exam):
                safe.append(exam)
        except Exception:  # noqa: BLE001 - an unreadable paper is not attachable
            logger.exception("Series %s: could not check attachment safety for exam %s",
                             series.pk, exam.pk)
    return safe


class AdminSlotAttachView(FounderRequiredMixin, View):
    """Place an existing reviewed, privately-stored test on an empty card."""

    def post(self, request, series_pk, slot_pk):
        raw = request.POST.get("exam_id", "")
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
            messages.error(request, "Choose a reviewed test to place on this card.")
            return redirect("founder:admin_slot_pdf_upload", series_pk=series_pk, slot_pk=slot_pk)
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
                slot = get_object_or_404(SeriesSlot.objects.select_for_update(), pk=slot_pk, series=series)
                if slot.exam_id or slot.source_paper_id:
                    raise ValidationError("This card already has a source or a test.")
                exam = get_object_or_404(
                    Exam.objects.select_for_update(), pk=int(raw), creator=user,
                    is_private_practice=False, is_classroom_only=False, series_slot__isnull=True)
                if _real_attempts(exam).exists():
                    raise ValidationError("That test already has candidate attempts and cannot be moved.")
                slot.exam = exam
                slot.full_clean()
                exam.is_free = slot_is_free(slot)
                exam.save(update_fields=["is_free"])
                slot.save(update_fields=["exam"])
                founder_audit(user, "FOUNDER_SERIES_TEST_ATTACHED",
                              f"Attached exam #{exam.pk} to series #{series.pk} slot {slot.position}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect("founder:admin_slot_pdf_upload", series_pk=series_pk, slot_pk=slot_pk)
        messages.success(
            request, f"Existing test placed on card {slot.position}. Review it, then run a trial.")
        return redirect("founder:admin_slot_preview", series_pk=series.pk, slot_pk=slot.pk)


class AdminSlotReviewView(FounderPaperReviewView):
    """Review a slot's source and publish it as the slot's immutable test."""

    def resolve_slot(self, request, series_pk, slot_pk, paper_id):
        slot = get_object_or_404(
            SeriesSlot.objects.select_related("series", "source_paper"),
            pk=slot_pk, series_id=series_pk)
        if not slot.source_paper_id or slot.source_paper_id != paper_id:
            raise Http404()
        if slot.source_paper.uploaded_by_id != request.user.pk:
            raise Http404()
        if slot.source_paper.is_student_private or not slot.source_paper.is_classroom_private:
            raise Http404()
        return slot

    def back_url(self, slot):
        return reverse("founder:admin_series_detail", args=[slot.series_id])

    def review_url(self, slot):
        if not slot.source_paper_id:
            return reverse("founder:admin_series_detail", args=[slot.series_id])
        return reverse("founder:admin_slot_review",
                       args=[slot.series_id, slot.pk, slot.source_paper_id])

    def published_redirect(self, request, slot):
        _sync_slot_pricing(slot.series)
        messages.success(
            request, f"Test {slot.position} is published. Review the paper, then run a trial.")
        return redirect("founder:admin_slot_preview",
                        series_pk=slot.series_id, slot_pk=slot.pk)


class AdminSlotSettingsView(FounderRequiredMixin, View):
    def get(self, request, series_pk, slot_pk):
        series, slot = self._slot(series_pk, slot_pk)
        if not slot.exam_id:
            messages.error(request, "Create the test first, then edit its settings.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        return render(request, "founder/admin_slot_settings.html",
                      context(series=series, slot=slot,
                              form=SlotExamSettingsForm(instance=slot.exam),
                              attempt_count=_real_attempts(slot.exam).count()))

    def post(self, request, series_pk, slot_pk):
        series, slot = self._slot(series_pk, slot_pk)
        if not slot.exam_id:
            messages.error(request, "Create the test first, then edit its settings.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        form = SlotExamSettingsForm(request.POST, instance=slot.exam)
        if not form.is_valid():
            return render(request, "founder/admin_slot_settings.html",
                          context(series=series, slot=slot, form=form,
                                  attempt_count=_real_attempts(slot.exam).count()))
        try:
            with transaction.atomic():
                user = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
                slot = get_object_or_404(SeriesSlot.objects.select_for_update(), pk=slot_pk, series=series)
                if not slot.exam_id:
                    raise ValidationError("This slot no longer has a test.")
                exam = Exam.objects.select_for_update().get(pk=slot.exam_id)
                form = SlotExamSettingsForm(request.POST, instance=exam)
                if not form.is_valid():
                    raise ValidationError("Check the values and try again.")
                form.save()
                founder_audit(user, "FOUNDER_SERIES_TEST_UPDATED",
                              f"Updated settings of series #{series.pk} slot {slot.position}.")
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
            return render(request, "founder/admin_slot_settings.html",
                          context(series=series, slot=slot, form=form,
                                  attempt_count=_real_attempts(slot.exam).count()))
        messages.success(request, "Test settings saved. Existing attempts keep the paper they already received.")
        return redirect("founder:admin_series_detail", pk=series.pk)

    @staticmethod
    def _slot(series_pk, slot_pk):
        series = _series_or_404(series_pk)
        return series, _slot_or_404(series, slot_pk)


class AdminSlotActionView(FounderRequiredMixin, View):
    """Open, close or detach one test. Never destructive to candidate work."""

    def post(self, request, series_pk, slot_pk):
        action = request.POST.get("action")
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
            slot = get_object_or_404(
                SeriesSlot.objects.select_for_update(of=("self",)).select_related("exam"),
                pk=slot_pk, series=series)
            exam = (Exam.objects.select_for_update().get(pk=slot.exam_id)
                    if slot.exam_id else None)
            if action in ("open", "close"):
                if not exam:
                    messages.error(request, "This slot has no test to open or close.")
                else:
                    exam.status = PUBLISHED if action == "open" else DRAFT
                    exam.save(update_fields=["status"])
                    founder_audit(user, "FOUNDER_SERIES_TEST_OPENED" if action == "open"
                                  else "FOUNDER_SERIES_TEST_CLOSED",
                                  f"{'Opened' if action == 'open' else 'Closed'} series "
                                  f"#{series.pk} slot {slot.position}.")
                    messages.success(request, (
                        f"Test {slot.position} is now open to students."
                        if action == "open" else
                        f"Test {slot.position} is closed. Its questions, keys and results are kept."))
            elif action == "detach":
                if not exam:
                    messages.error(request, "This slot has no test to detach.")
                elif _real_attempts(exam).exists():
                    messages.error(request, "Students have attempted this test; it cannot be detached.")
                elif series.is_active:
                    messages.error(request, "Hide the series before detaching a test from it.")
                elif _series_has_checkouts(series):
                    messages.error(request, "This series has purchases; its published tests must stay.")
                else:
                    exam.status = DRAFT
                    exam.is_free = True
                    exam.save(update_fields=["status", "is_free"])
                    slot.exam = None
                    slot.save(update_fields=["exam"])
                    founder_audit(user, "FOUNDER_SERIES_TEST_DETACHED",
                                   f"Detached series #{series.pk} slot {slot.position}; kept the paper as a draft.")
                    messages.success(request, f"Test {slot.position} was removed from the series. "
                                              "Its questions remain saved as a draft exam.")
            else:
                raise Http404()
        return redirect("founder:admin_series_detail", pk=series_pk)


class AdminStudentPreviewView(FounderRequiredMixin, View):
    """The student catalogue page, exactly as a candidate of that track sees it.

    Founders are not students, so the real student views correctly refuse them.
    This read-only mirror renders the same templates with the owner's eyes: no
    checkout, no attempt, and every card shown unlocked so a missing or
    mispriced card is obvious before students find it.
    """

    def get(self, request, pk=None):
        from apps.exams.series import slot_ready
        from apps.payments.gateway import gateway_ready

        if pk is None:
            groups = []
            for series in (TestSeries.objects.filter(is_active=True)
                           .annotate(assigned_count=Count("slots", filter=Q(slots__exam__isnull=False)))
                           .order_by("track", "title")):
                groups.append({"series": series, "assigned_count": series.assigned_count,
                               "owned": True})
            return render(request, "exams/series_catalog.html",
                          context(preview=True, groups=groups, series=None))
        series = _series_or_404(pk)
        rows = []
        for slot in series.slots.select_related("series", "exam").order_by("position"):
            available = bool(slot.exam_id and slot_ready(slot))
            rows.append({
                "slot": slot, "available": available, "free": slot_is_free(slot),
                "has_exam": bool(slot.exam_id),
                "is_open": bool(slot.exam_id and slot.exam.status == PUBLISHED),
                "unlocked": True, "attempt": None,
            })
        return render(request, "exams/series.html", context(
            preview=True, series=series, rows=rows, owned=True,
            on_sale=series_on_sale(series), gateway_ready=gateway_ready()))


# ---------------------------------------------------------------------------
# Founder preview and trial runs
# ---------------------------------------------------------------------------

class AdminSlotPreviewView(FounderRequiredMixin, View):
    """Full paper view with confirmed keys — exactly what will be sold."""

    def get(self, request, series_pk, slot_pk):
        series = _series_or_404(series_pk)
        slot = _slot_or_404(series, slot_pk)
        if not slot.exam_id:
            messages.error(request, "This slot has no published test yet.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        exam = slot.exam
        items = []
        for item in (exam.exam_questions.select_related("question")
                     .prefetch_related("question__options", "question__figures")
                     .order_by("order", "id")):
            question = item.question
            options = list(question.options.all())
            figures = list(question.figures.all())
            crops = [figure for figure in figures if figure.source == "question_crop"]
            items.append({
                "order": item.order,
                "question": question,
                "options": options,
                "correct_keys": [option.option_key for option in options if option.is_correct],
                "typed_key": (str(question.numeric_key)
                              if question.question_type == Question.QuestionType.NUMERICAL
                              and question.numeric_key is not None else ""),
                # One original image per question: the full-question crop
                # already contains the statement, table, diagram and choices,
                # so the supplementary snapshots are not repeated here.
                "figures": crops or figures,
                "show_question_image": not crops,
                "positive_marks": item.positive_marks,
                "negative_marks": item.negative_marks,
                "question_type": question.get_question_type_display(),
            })
        preview = ExamAttempt.objects.filter(
            exam=exam, student=request.user, is_preview=True).order_by("-started_at").first()
        return render(request, "founder/admin_slot_preview.html", context(
            series=series, slot=slot, exam=exam, items=items,
            keyed=series_keys_confirmed(exam), ready=slot_content_ready(slot),
            is_open=exam.status == PUBLISHED,
            preview_attempt=preview,
        ))


class AdminSlotTakeView(FounderRequiredMixin, View):
    """Start the real CBT interface as a founder-only trial attempt."""

    def post(self, request, series_pk, slot_pk):
        with transaction.atomic():
            user = lock_founder_for_write(request)
            series = get_object_or_404(TestSeries.objects.select_for_update(), pk=series_pk)
            slot = get_object_or_404(SeriesSlot.objects.select_for_update(),
                                     pk=slot_pk, series=series)
            if not slot.exam_id:
                messages.error(request, "Create the test before running it.")
                return redirect("founder:admin_series_detail", pk=series.pk)
            exam = Exam.objects.select_for_update().get(pk=slot.exam_id)
            if exam.status != PUBLISHED:
                messages.error(request, "Open the test before running it.")
                return redirect("founder:admin_slot_preview", series_pk=series.pk, slot_pk=slot.pk)
            # A founder gets exactly one trial at a time and it never competes
            # with candidate results.
            ExamAttempt.objects.filter(exam=exam, student=user, is_preview=True).delete()
            attempt = ExamAttempt.objects.create(
                exam=exam, student=user, status=ExamAttempt.AttemptStatus.IN_PROGRESS,
                total_marks=exam.total_marks, is_preview=True)
            attempt.expires_at = attempt.started_at + timedelta(minutes=exam.duration_minutes)
            ordered = list(exam.exam_questions.select_related("question").order_by("order", "id"))
            if not ordered:
                raise Http404()
            if exam.shuffle_questions:
                random.shuffle(ordered)
            ExamResponse.objects.bulk_create([
                ExamResponse(attempt=attempt, exam_question=item, order=index + 1,
                             is_visited=(index == 0))
                for index, item in enumerate(ordered)
            ])
            attempt.last_active_question = ordered[0]
            attempt.save(update_fields=["expires_at", "last_active_question"])
            founder_audit(user, "FOUNDER_SERIES_TEST_TRIAL",
                          f"Started a founder-only trial of series #{series.pk} slot {slot.position}.")
        return redirect("exams:exam_session", attempt_uuid=attempt.attempt_uuid)


class AdminExitPreviewView(FounderRequiredMixin, View):
    """Discard a founder trial attempt so it can never be mistaken for a result."""

    def post(self, request, attempt_uuid):
        attempt = get_object_or_404(
            ExamAttempt.objects.select_related("exam"), attempt_uuid=attempt_uuid,
            student=request.user, is_preview=True)
        slot = getattr(attempt.exam, "series_slot", None)
        with transaction.atomic():
            user = lock_founder_for_write(request)
            ExamAttempt.objects.filter(pk=attempt.pk, student=user, is_preview=True).delete()
            founder_audit(user, "FOUNDER_SERIES_TRIAL_DISCARDED",
                          f"Discarded a founder trial of exam #{attempt.exam_id}.")
        messages.success(request, "Trial run discarded; no candidate record remains.")
        if slot:
            return redirect("founder:admin_slot_preview", series_pk=slot.series_id, slot_pk=slot.pk)
        return redirect("founder:admin_series")


class AdminSlotResultsView(FounderRequiredMixin, View):
    """Real candidate results for one test, with totals the founder can audit."""

    def get(self, request, series_pk, slot_pk):
        series = _series_or_404(series_pk)
        slot = _slot_or_404(series, slot_pk)
        if not slot.exam_id:
            messages.error(request, "This slot has no test yet.")
            return redirect("founder:admin_series_detail", pk=series.pk)
        exam = slot.exam
        attempts = (ExamAttempt.objects.filter(exam=exam, is_preview=False)
                    .select_related("student").order_by("-started_at"))
        previews = (ExamAttempt.objects.filter(exam=exam, is_preview=True)
                    .select_related("student").order_by("-started_at"))
        return render(request, "founder/admin_slot_results.html", context(
            series=series, slot=slot, exam=exam,
            attempts=attempts, previews=previews,
            total=attempts.count(),
            submitted=attempts.filter(status__in=ExamAttempt.FINAL_STATUSES).count(),
        ))


# ---------------------------------------------------------------------------
# Founder-only private question assets
# ---------------------------------------------------------------------------

class AdminQuestionImageView(FounderRequiredMixin, View):
    def get(self, request, pk):
        question = get_object_or_404(
            Question, pk=pk, exam_instances__series_slot__isnull=False)
        return _private_file_response(question.private_image, "image/png")


class AdminQuestionFigureView(FounderRequiredMixin, View):
    def get(self, request, pk):
        figure = get_object_or_404(
            QuestionFigure, pk=pk, question__exam_instances__series_slot__isnull=False)
        return _private_file_response(figure.private_image, "image/png")
