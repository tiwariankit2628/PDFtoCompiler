"""Series-scoped discovery, readiness and access; empty slots are not tests."""
from django.db.models import Count, Q
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.views import View

from apps.core.exam_targets import exam_matches_student, targets_for_track
from apps.core.permissions import AdminRequiredMixin, StudentRequiredMixin
from apps.core.utils import log_audit
from apps.payments.packs import has_complimentary_access, has_series_access
from .models import Exam, ExamAttempt, ExamQuestion, SeriesSlot, TestSeries
from .syllabus import syllabus_response


def series_content_is_private(exam):
    """Paid series may only contain exclusive snapshots with private assets.

    Ordinary question-bank images can live under publicly served MEDIA_ROOT;
    treating their URLs as gated would give a false impression of protection.
    The series publishing workflow instead copies reviewed questions and images
    into private storage, without mutating the source paper or other exams.
    """
    from apps.questions.models import Question, QuestionFigure, QuestionOption
    questions = Question.objects.filter(exam_instances__exam=exam)
    if not questions.exists() or questions.filter(Q(is_private_practice=True) | Q(is_classroom_snapshot=False)).exists():
        return False
    if questions.exclude(Q(image="") | Q(image__isnull=True)).exists():
        return False
    if QuestionOption.objects.filter(question__in=questions).exclude(Q(image="") | Q(image__isnull=True)).exists():
        return False
    if QuestionFigure.objects.filter(question__in=questions).exclude(Q(image="") | Q(image__isnull=True)).exists():
        return False
    if ExamQuestion.objects.filter(question__in=questions).exclude(exam=exam).exists():
        return False
    # A path in a database row is not enough: do not sell a broken paper if
    # its privately stored question/option figures have disappeared.
    try:
        for question in questions.prefetch_related("figures"):
            if question.private_image and not question.private_image.storage.exists(question.private_image.name):
                return False
            for figure in question.figures.all():
                if not figure.private_image or not figure.private_image.storage.exists(figure.private_image.name):
                    return False
    except (OSError, ValueError):
        return False
    return True


def series_keys_confirmed(exam):
    """A commercial series is not offered until every key is gradeable."""
    from apps.questions.models import AnswerStatus, Question
    from .typed_responses import typed_key_is_gradeable
    items = exam.exam_questions.select_related("question").prefetch_related("question__options")
    for item in items:
        question = item.question
        options = list(question.options.all())
        if question.answer_status != AnswerStatus.MANUALLY_VERIFIED:
            return False
        if question.question_type == Question.QuestionType.MCQ_SINGLE:
            if len([option for option in options if option.is_correct]) != 1:
                return False
        elif question.question_type in (Question.QuestionType.MCQ_MULTIPLE, Question.QuestionType.NUMERICAL):
            if not typed_key_is_gradeable(question, options, positive=item.positive_marks,
                                          negative=item.negative_marks, key_confirmed=True):
                return False
        else:
            return False
    return bool(items)


def slot_content_ready(slot):
    """Check content independently of whether its series is public yet."""
    if not slot.exam_id:
        return False
    exam = slot.exam
    pattern = slot.series.pattern
    if pattern is not None:
        from .patterns import exam_pattern_problems
        # A paper that no longer matches its declared pattern teaches the wrong
        # exam: it stays unpublished-ready=false until the structure is fixed.
        if exam_pattern_problems(exam, pattern):
            return False
    allowed = targets_for_track(slot.series.track)
    return bool(exam.status == Exam.ExamStatus.PUBLISHED and not exam.is_private_practice
                and not exam.is_classroom_only and exam.target_type in allowed
                and exam.exam_questions.exists()
                and not exam.exam_questions.exclude(question__target_type__in=allowed).exists()
                and series_content_is_private(exam)
                and not exam.classroom_sessions.exists()
                and (not exam.end_time or exam.end_time > timezone.now()))


def slot_ready(slot):
    return bool(slot.series.is_active and slot_content_ready(slot))


def _resolve_series(series):
    # Retain the old helper API for the original series only, not a random
    # newly created series on the same track.
    if isinstance(series, str):
        return TestSeries.objects.filter(legacy_product=f"series_{series}").first()
    return series


def series_content_complete(series):
    series = _resolve_series(series)
    if not series:
        return False
    slots = list(series.slots.select_related("series", "exam").order_by("position"))
    return (len(slots) == series.expected_tests
            and [s.position for s in slots] == list(range(1, series.expected_tests + 1))
            and all(slot_content_ready(s) and series_keys_confirmed(s.exam) for s in slots))


def series_ready(series):
    series = _resolve_series(series)
    return bool(series and series.is_active and series_content_complete(series))


def series_on_sale(series):
    """Incremental sales require at least one usable paid test, not a pre-sale."""
    if not series or not series.is_active or not series.price_paise:
        return False
    if series.release_mode != TestSeries.ReleaseMode.INCREMENTAL:
        return series_ready(series)
    return any(slot_ready(slot) and series_keys_confirmed(slot.exam)
               for slot in series.slots.select_related("series", "exam").filter(position__gt=series.free_test_count))


def slot_is_free(slot):
    return slot.series.price_paise == 0 or slot.position <= slot.series.free_test_count


def series_start_allowed(user, exam):
    slot = SeriesSlot.objects.select_related("series", "exam").filter(exam=exam).first()
    if not slot:
        return None  # ordinary institutional test
    if not user.is_student or slot.series.track != user.exam_track or not exam_matches_student(user, exam):
        return False
    if not slot_ready(slot):
        return False
    return slot_is_free(slot) or has_series_access(user, slot.series)


class SeriesOperatorView(AdminRequiredMixin, View):
    """Readiness and one-way key release; never fabricate or replace papers."""
    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        patch_cache_control(response, private=True, no_store=True)
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def get(self, request):
        groups = []
        for series in TestSeries.objects.order_by("track"):
            rows = []
            for slot in series.slots.select_related("series", "exam").order_by("position"):
                rows.append({"slot": slot, "ready": slot_ready(slot), "free": slot_is_free(slot),
                             "keys_confirmed": bool(slot.exam_id and series_keys_confirmed(slot.exam))})
            groups.append({"series": series, "rows": rows, "on_sale": series_on_sale(series)})
        return render(request, "exams/series_operator.html", {"groups": groups})


class SeriesReleaseKeysView(AdminRequiredMixin, View):
    def post(self, request, pk):
        with transaction.atomic():
            # The legacy admin endpoint cannot release a new founder-managed
            # series' keys without the founder's separate step-up.
            slot = get_object_or_404(SeriesSlot.objects.select_related("series"), pk=pk, exam__isnull=False,
                                     source_paper__isnull=True, series__legacy_product__isnull=False)
            exam = get_object_or_404(Exam.objects.select_for_update(), pk=slot.exam_id)
            if not exam.allow_review_answers:
                exam.allow_review_answers = True
                exam.save(update_fields=["allow_review_answers"])
                log_audit(request.user, "SERIES_KEYS_RELEASED", f"Released keys for {slot.series.track} series slot {slot.position}.", request=request)
        messages.success(request, "Answer keys and explanations are released for this series test. Existing scores are unchanged.")
        response = redirect("exams:series_operator")
        patch_cache_control(response, private=True, no_store=True)
        return response


class SeriesView(StudentRequiredMixin, View):
    """One card per published series; individual tests live on its detail page."""
    def get(self, request):
        groups = []
        visible = TestSeries.objects.filter(track=request.user.exam_track, is_active=True).annotate(
            assigned_count=Count("slots", filter=Q(slots__exam__isnull=False))).order_by("title", "pk")
        for series in visible:
            # Do not inspect every question and file in every series just to
            # render the catalog. Exact availability is checked on its page.
            groups.append({"series": series, "assigned_count": series.assigned_count,
                           "owned": has_series_access(request.user, series)})
        return render(request, "exams/series_catalog.html", {"groups": groups})


class SeriesDetailView(StudentRequiredMixin, View):
    def get(self, request, pk):
        series = get_object_or_404(TestSeries, pk=pk, track=request.user.exam_track, is_active=True)
        owned = has_series_access(request.user, series)
        slots = list(series.slots.select_related("series", "exam").order_by("position"))
        attempts = {a.exam_id: a for a in ExamAttempt.objects.filter(
            student=request.user, exam_id__in=[s.exam_id for s in slots if s.exam_id]).order_by("started_at")}
        rows = []
        for slot in slots:
            available = bool(slot.exam_id and slot_ready(slot) and exam_matches_student(request.user, slot.exam))
            rows.append({"slot": slot, "available": available, "free": slot_is_free(slot),
                         "has_exam": bool(slot.exam_id),
                         "is_open": bool(slot.exam_id and slot.exam.status == Exam.ExamStatus.PUBLISHED),
                         "unlocked": slot_is_free(slot) or owned, "attempt": attempts.get(slot.exam_id)})
        from apps.payments.gateway import gateway_ready
        from apps.library.models import LibraryChapter
        library_pages = (LibraryChapter.objects
                         .filter(track=series.track, is_active=True)
                         .aggregate(total=Count("pages"))["total"] or 0)
        return render(request, "exams/series.html", {"series": series, "rows": rows, "owned": owned,
                      "complimentary": has_complimentary_access(request.user, series),
                      "library_pages": library_pages,
                      "on_sale": series_on_sale(series), "gateway_ready": gateway_ready()})


class SeriesSyllabusView(StudentRequiredMixin, View):
    """The series' one syllabus PDF, for students of that exam track.

    Open to any active student of the track, whether or not the series is paid:
    the point of the syllabus is to be read before the first payment.
    """

    def get(self, request, pk):
        series = get_object_or_404(
            TestSeries, pk=pk, track=request.user.exam_track, is_active=True)
        return syllabus_response(series, download=request.GET.get("download") == "1")
