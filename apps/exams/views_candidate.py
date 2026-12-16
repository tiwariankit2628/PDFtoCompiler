"""
Candidate Computer-Based Testing (CBT) Examination Engine Views.
Handles candidate instructions, exam launch, live timed examination session,
real-time answer autosave, navigation palette synchronization, anti-cheat event logging,
server-authoritative timeout, and atomic final evaluation and submission.
"""
import json
import random
import time
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import F, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.views import View
from django.views.generic import DetailView, ListView

from apps.accounts.models import User
from apps.core.permissions import ActiveUserRequiredMixin
from apps.core.exam_targets import ExamTarget, exam_matches_student, student_exam_queryset
from apps.core.utils import log_audit
from apps.questions.presentation import missing_crop_pages, primary_question_crops, use_original_image
from .models import Category, Exam, ExamAttempt, ExamQuestion, ExamResponse, ExamSecurityLog
from .sections import SUBJECT_COLOURS, palette_sections


class ExamCatalogView(ActiveUserRequiredMixin, ListView):
    """
    Searchable, filterable catalog of published CBT examinations available for candidates.
    """

    model = Exam
    template_name = "exams/exam_catalog.html"
    context_object_name = "exams"
    paginate_by = 12

    def get_queryset(self):
        now = timezone.now()
        qs = (
            Exam.objects.filter(status=Exam.ExamStatus.PUBLISHED, is_private_practice=False, is_classroom_only=False,
                                series_slot__isnull=True, classroom_sessions__isnull=True)
            .filter(Q(start_time__isnull=True) | Q(start_time__lte=now))
            .filter(Q(end_time__isnull=True) | Q(end_time__gte=now))
            .select_related("category")
            .prefetch_related("exam_questions")
        )

        qs = student_exam_queryset(qs, self.request.user)
        if not self.request.user.is_student:
            qs = qs.filter(target_type__in=ExamTarget.values)
        cat_slug = self.request.GET.get("category", "").strip()
        if cat_slug:
            qs = qs.filter(category__slug=cat_slug)

        search_query = self.request.GET.get("q", "").strip()
        if search_query:
            qs = qs.filter(
                Q(title__icontains=search_query)
                | Q(subject__icontains=search_query)
                | Q(topics__icontains=search_query)
                | Q(target_exam__icontains=search_query)
            )

        filter_type = self.request.GET.get("type", "").strip()
        if filter_type == "free":
            qs = qs.filter(is_free=True)
        elif filter_type == "premium":
            qs = qs.filter(is_free=False)

        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Do not expose unrelated category names in a student's filter.
        context["categories"] = Category.objects.filter(is_active=True, pk__in=self.get_queryset().values("category_id")).distinct()
        context["selected_category"] = self.request.GET.get("category", "")
        context["selected_type"] = self.request.GET.get("type", "")
        context["search_query"] = self.request.GET.get("q", "")
        return context


class ExamInstructionsView(ActiveUserRequiredMixin, DetailView):
    """
    Pre-examination instructions and readiness checkpoint.
    Displays syllabus, duration, marking scheme, rules, and palette explanation.
    Provides 'Start Examination' or 'Resume Examination' CTA.
    """

    model = Exam
    template_name = "exams/exam_instructions.html"
    context_object_name = "exam"
    slug_field = "slug"
    slug_url_kwarg = "slug"

    def get_queryset(self):
        qs = super().get_queryset().filter(is_classroom_only=False).filter(Q(is_private_practice=False) | Q(is_private_practice=True, creator=self.request.user))
        return student_exam_queryset(qs, self.request.user, include_active=True)

    def get(self, request, *args, **kwargs):
        exam = self.get_object()
        if request.user.is_student and hasattr(exam, "series_slot"):
            from .series import series_start_allowed
            active = exam.attempts.filter(student=request.user, status=ExamAttempt.AttemptStatus.IN_PROGRESS).first()
            if not (active and not active.is_expired) and not series_start_allowed(request.user, exam):
                messages.warning(request, "This series test is unavailable or requires the matching series pack.")
                return redirect("exams:series")
        response = super().get(request, *args, **kwargs)
        if self.object.is_private_practice or hasattr(self.object, "series_slot"):
            patch_cache_control(response, private=True, no_store=True)
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        exam = self.object
        user = self.request.user
        now = timezone.now()

        # Check existing attempts
        user_attempts = ExamAttempt.objects.filter(exam=exam, student=user).order_by("-started_at")
        active_attempt = user_attempts.filter(status=ExamAttempt.AttemptStatus.IN_PROGRESS).first()

        # Handle active attempt timeout check
        if active_attempt and active_attempt.is_expired:
            active_attempt.auto_timeout_if_expired()
            active_attempt = None

        # Classroom sessions have their own attempt/retake policy and must not
        # consume the institutional exam's attempt limit.
        completed_count = user_attempts.filter(
            classroom_session__isnull=True, status__in=ExamAttempt.FINAL_STATUSES,
        ).count()

        # Eligibility checks
        can_start = True
        block_reason = ""

        if exam.status != Exam.ExamStatus.PUBLISHED:
            can_start = False
            block_reason = "This examination is not currently published."
        elif exam.start_time and now < exam.start_time:
            can_start = False
            block_reason = f"This examination is scheduled to open on {exam.start_time.strftime('%b %d, %Y at %I:%M %p')}."
        elif exam.end_time and now > exam.end_time:
            can_start = False
            block_reason = "This examination has expired and is no longer accepting new attempts."
        elif exam.total_questions_count == 0:
            can_start = False
            block_reason = "This examination does not currently have questions assigned."
        elif exam.max_attempts > 0 and completed_count >= exam.max_attempts and not active_attempt:
            can_start = False
            block_reason = f"You have reached the maximum allowed attempts ({exam.max_attempts}) for this examination."

        context["series_exam"] = hasattr(exam, "series_slot")
        if not exam.is_private_practice and not active_attempt:
            from .series import series_start_allowed
            series_allowed = series_start_allowed(user, exam)
            if series_allowed is False:
                can_start, block_reason = False, "This test requires the matching series pack or is not ready."
            elif series_allowed is True and user_attempts.exclude(status=ExamAttempt.AttemptStatus.IN_PROGRESS).exists():
                can_start, block_reason = False, "You have already completed this test. Retakes are not available."
            elif exam.classroom_sessions.exists():
                can_start, block_reason = False, "Join this test using the classroom code."
            context["series_exam"] = series_allowed is not None
        if exam.is_private_practice:
            from apps.payments.services import private_attempt_limit
            limit = private_attempt_limit(user, exam)
            context["private_attempt_limit"] = limit
            if limit is not None and completed_count >= limit and not active_attempt:
                can_start = False
                block_reason = f"You have reached the practice attempt limit ({limit}) for this test."

        # Sections
        sections = list(
            exam.exam_questions.values_list("section", flat=True)
            .distinct()
            .order_by("section")
        )
        if not sections or sections == [""]:
            sections = ["General"]

        context.update(
            {
                "active_attempt": active_attempt,
                "completed_count": completed_count,
                "can_start": can_start,
                "block_reason": block_reason,
                "sections": sections,
                "total_questions": exam.total_questions_count,
            }
        )
        return context


class ExamStartView(ActiveUserRequiredMixin, View):
    """
    Validates candidate eligibility and starts or resumes an examination session.
    Populates candidate-specific ExamResponse records with optional question randomization.
    """

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except User.DoesNotExist:
            # Authentication may have loaded the account before an admin
            # deleted it. The locked start must not create an orphan attempt.
            raise Http404() from None
        except OperationalError as exc:
            # SQLite can report contention while the authentication middleware
            # lazily loads the user, before post() can retry its transaction.
            if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                raise
            response = HttpResponse("Exams are busy. Please retry your request.", status=503)
            response["Retry-After"] = "1"
            return response

    def post(self, request, slug):
        candidates = Exam.objects.filter(is_classroom_only=False).filter(
            Q(is_private_practice=False) | Q(is_private_practice=True, creator=request.user))
        exam = get_object_or_404(candidates, slug=slug)
        if exam.is_private_practice:
            return self.start_private(request, exam)
        for retry in range(5):
            try:
                return self._start_public_once(request, exam)
            except OperationalError as exc:
                if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                    raise
                if retry == 4:
                    response = HttpResponse("Exams are busy. Please retry; any active timer continues.", status=503)
                    response["Retry-After"] = "1"
                    return response
                time.sleep(0.025 * (2 ** retry))

    def _start_public_once(self, request, exam):
        from apps.payments.services import lock_practice_user
        with transaction.atomic():
            user = lock_practice_user(request.user)
            if not user.is_active:
                raise PermissionDenied()
            # A founder can archive a series only while it has no attempts or
            # checkouts. Serialize a new start with that decision and with
            # changes to the series' free/paid settings. The established order
            # is account -> series -> exam, shared with founder authoring.
            from .models import SeriesSlot, TestSeries
            series_id = SeriesSlot.objects.filter(exam_id=exam.pk).values_list("series_id", flat=True).first()
            if series_id is not None:
                TestSeries.objects.select_for_update().get(pk=series_id)
            exam = get_object_or_404(Exam.objects.select_for_update(), pk=exam.pk,
                                     is_private_practice=False, is_classroom_only=False)
            now = timezone.now()

            # 1. Check for active attempt
            active_attempt = ExamAttempt.objects.filter(
                exam=exam,
                student=user,
                status=ExamAttempt.AttemptStatus.IN_PROGRESS,
            ).first()

            if active_attempt:
                if active_attempt.is_expired:
                    active_attempt.auto_timeout_if_expired()
                else:
                    messages.info(request, "Resuming your active examination session.")
                    return redirect("exams:exam_session", attempt_uuid=active_attempt.attempt_uuid)

            # The middleware may have read the old verified address before a
            # concurrent profile edit committed. New starts use the locked row;
            # already-running attempts above are still resumable.
            if user.needs_email_verification:
                return redirect("accounts:verification_pending")

            # Re-check after locking the fresh user and test. Unknown questions
            # cannot be offered until an authorized reviewer classifies them.
            if not exam_matches_student(user, exam):
                from django.http import Http404
                raise Http404()

            from .series import series_start_allowed
            series_allowed = series_start_allowed(user, exam)
            if series_allowed is False:
                messages.error(request, "This series test is unavailable or requires its track-specific series pack.")
                return redirect("exams:series")
            if exam.classroom_sessions.exists():
                messages.error(request, "This test is available through its classroom join code.")
                return redirect("exams:classroom_join")
            if series_allowed is True:
                prior = ExamAttempt.objects.filter(exam=exam, student=user).exclude(
                    status=ExamAttempt.AttemptStatus.IN_PROGRESS).order_by("-started_at").first()
                if prior:
                    messages.info(request, "You have already completed this series test. Retakes are not available.")
                    return redirect("exams:exam_completed", attempt_uuid=prior.attempt_uuid)

            # 2. Status and schedule validations
            if exam.status != Exam.ExamStatus.PUBLISHED:
                messages.error(request, "This examination is not currently active.")
                return redirect("exams:exam_instructions", slug=exam.slug)

            if exam.start_time and now < exam.start_time:
                messages.error(request, "This examination has not started yet.")
                return redirect("exams:exam_instructions", slug=exam.slug)

            if exam.end_time and now > exam.end_time:
                messages.error(request, "This examination window has ended.")
                return redirect("exams:exam_instructions", slug=exam.slug)

            # 3. Attempt limit validation
            completed_count = ExamAttempt.objects.filter(
                exam=exam, student=user, classroom_session__isnull=True,
                status__in=ExamAttempt.FINAL_STATUSES,
            ).count()

            if exam.max_attempts > 0 and completed_count >= exam.max_attempts:
                messages.error(
                    request,
                    f"You have reached the maximum allowed attempts ({exam.max_attempts}) for this examination.",
                )
                return redirect("exams:exam_instructions", slug=exam.slug)

            # 4. Questions check
            exam_questions = list(
                exam.exam_questions.select_related("question").order_by("order", "id")
            )
            if not exam_questions:
                messages.error(request, "This examination has no questions assigned.")
                return redirect("exams:exam_instructions", slug=exam.slug)

            # 5. Atomic Attempt & Response Creation. auto_now_add supplies the
            # authoritative start, so derive the expiry from that exact value.
            with transaction.atomic():
                attempt = ExamAttempt.objects.create(
                    exam=exam,
                    student=user,
                    status=ExamAttempt.AttemptStatus.IN_PROGRESS,
                    total_marks=exam.total_marks,
                )
                attempt.expires_at = attempt.started_at + timedelta(minutes=exam.duration_minutes)

                # Question ordering
                ordered_questions = list(exam_questions)
                if exam.shuffle_questions:
                    random.shuffle(ordered_questions)

                responses = []
                for idx, eq in enumerate(ordered_questions):
                    responses.append(
                        ExamResponse(
                            attempt=attempt,
                            exam_question=eq,
                            order=idx + 1,
                            is_visited=(idx == 0),  # First question marked visited on launch
                        )
                    )
                ExamResponse.objects.bulk_create(responses)

                attempt.last_active_question = ordered_questions[0]
                attempt.save(update_fields=["last_active_question", "expires_at"])

                # Preserve the legacy institutional trial indicator, but a
                # series attempt is a separate allowance and must not consume it.
                if user.is_student and series_allowed is None and not user.free_test_attempted:
                    user.free_test_attempted = True
                    user.save(update_fields=["free_test_attempted"])

                log_audit(
                    user,
                    "EXAM_SESSION_STARTED",
                    f"Candidate started examination '{exam.title}' (Attempt #{attempt.id})",
                    request=request,
                )

            return redirect("exams:exam_session", attempt_uuid=attempt.attempt_uuid)

    def start_private(self, request, exam):
        # SQLite cannot lock rows with SELECT FOR UPDATE. A competing writer
        # may briefly hold the database lock; retry the whole transaction so
        # the winner's existing attempt is resumed rather than restarted.
        for retry in range(5):
            try:
                return self._start_private_once(request, exam)
            except OperationalError as exc:
                if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                    raise
                if retry == 4:
                    messages.warning(request, "Your test is busy. Please retry; any active timer continues.")
                    return redirect("exams:exam_instructions", slug=exam.slug)
                time.sleep(0.025 * (2 ** retry))

    def _start_private_once(self, request, exam):
        # The unique conditional constraint is a backstop on databases where
        # select_for_update is unavailable; an existing expiry is never reset.
        try:
            with transaction.atomic():
                from apps.payments.services import lock_practice_user
                user = lock_practice_user(request.user)
                if not user.is_active or not user.is_student:
                    raise PermissionDenied()
                exam = Exam.objects.select_for_update().get(pk=exam.pk, creator=user, is_private_practice=True)
                active = ExamAttempt.objects.select_for_update().filter(
                    exam=exam, student=user, status=ExamAttempt.AttemptStatus.IN_PROGRESS
                ).first()
                if active:
                    if active.is_expired:
                        active.submit_attempt(is_timeout=True)
                        return redirect("exams:exam_completed", attempt_uuid=active.attempt_uuid)
                    messages.info(request, "Resuming your existing practice attempt; the original timer continues.")
                    return redirect("exams:exam_session", attempt_uuid=active.attempt_uuid)
                if user.needs_email_verification:
                    return redirect("accounts:verification_pending")
                if not exam_matches_student(user, exam):
                    from django.http import Http404
                    raise Http404()
                if exam.status != Exam.ExamStatus.PUBLISHED or exam.duration_minutes <= 0:
                    messages.error(request, "This practice test is not available.")
                    return redirect("questions:practice_list")
                exam_questions = list(exam.exam_questions.select_related("question").order_by("order", "id"))
                if not exam_questions:
                    messages.error(request, "This practice test contains no questions.")
                    return redirect("questions:practice_list")
                from apps.payments.services import private_attempt_limit
                limit = private_attempt_limit(user, exam)
                completed = ExamAttempt.objects.filter(exam=exam, student=user).exclude(
                    status=ExamAttempt.AttemptStatus.IN_PROGRESS).order_by("-started_at")
                if limit is not None and completed.count() >= limit:
                    messages.info(request, "You have already completed this practice test. Retakes are not available.")
                    return redirect("exams:exam_completed", attempt_uuid=completed.first().attempt_uuid)
                attempt = ExamAttempt.objects.create(
                    exam=exam, student=user, is_private_practice=True,
                    status=ExamAttempt.AttemptStatus.IN_PROGRESS, total_marks=exam.total_marks,
                )
                # auto_now_add supplies the authoritative start; expiry is
                # derived once from that exact timestamp and never refreshed.
                attempt.expires_at = attempt.started_at + timedelta(minutes=exam.duration_minutes)
                ordered = list(exam_questions)
                if exam.shuffle_questions:
                    random.shuffle(ordered)
                ExamResponse.objects.bulk_create([
                    ExamResponse(attempt=attempt, exam_question=eq, order=idx + 1, is_visited=(idx == 0))
                    for idx, eq in enumerate(ordered)
                ])
                attempt.last_active_question = ordered[0]
                attempt.save(update_fields=["expires_at", "last_active_question"])
        except IntegrityError:
            # Another simultaneous start won the unique active-attempt race.
            active = ExamAttempt.objects.filter(
                exam=exam, student=request.user, is_private_practice=True,
                status=ExamAttempt.AttemptStatus.IN_PROGRESS,
            ).first()
            if not active:
                raise
            return redirect("exams:exam_session", attempt_uuid=active.attempt_uuid)
        return redirect("exams:exam_session", attempt_uuid=attempt.attempt_uuid)


class ExamSessionView(ActiveUserRequiredMixin, View):
    """
    Dedicated Candidate Computer-Based Testing (CBT) Interface.
    Full-screen test environment with timer, question renderer, palette,
    and anti-cheat monitoring. Correct answers and explanations are NEVER sent to the client.
    """

    def get(self, request, attempt_uuid):
        attempt = get_object_or_404(
            ExamAttempt.objects.select_related("exam", "student"),
            attempt_uuid=attempt_uuid,
        )

        # Strict security: Only the candidate who started this attempt can access it
        if attempt.student != request.user:
            raise PermissionDenied("You do not have permission to access another candidate's examination session.")

        # If expired or already submitted, redirect to completion page
        if attempt.status != ExamAttempt.AttemptStatus.IN_PROGRESS or attempt.is_expired:
            attempt.auto_timeout_if_expired()
            return redirect("exams:exam_completed", attempt_uuid=attempt.attempt_uuid)

        exam = attempt.exam
        is_series = not attempt.classroom_session_id and hasattr(exam, "series_slot")

        # Fetch candidate responses with attached questions and options
        responses_qs = (
            attempt.responses.select_related(
                "exam_question__question",
                "selected_option",
            )
            .prefetch_related("exam_question__question__options__figures", "exam_question__question__figures")
            .order_by("order", "id")
        )

        # Prepare sanitized questions payload (SECURITY: never expose is_correct or explanation)
        questions_payload = []
        sections_map = {}
        section_entries = []

        def figure_url(fig):
            if exam.is_private_practice:
                return reverse("questions:practice_bank_figure", args=[fig.pk]) if fig.private_image else None
            if exam.is_classroom_only:
                return reverse("exams:classroom_attempt_figure", args=[attempt.attempt_uuid, fig.pk]) if fig.private_image else None
            if is_series:
                return reverse("exams:series_attempt_figure", args=[attempt.attempt_uuid, fig.pk]) if fig.private_image else None
            return fig.image.url if fig.image else None

        for resp in responses_qs:
            eq = resp.exam_question
            q = eq.question

            # An image-first question is shown as the original-PDF crop with A/B/C/D
            # buttons. The printed choices live inside the image, so options must
            # stay in fixed A..E order (never shuffled) to match the picture.
            all_q_figures = list(q.figures.all())
            private_images = bool(exam.is_private_practice or exam.is_classroom_only or is_series)
            wants_crop = use_original_image(q, image_first=exam.image_first_mode, private=private_images)
            crop_figures = primary_question_crops(q, image_first=wants_crop, private=private_images)
            crop_urls = [u for u in (figure_url(f) for f in crop_figures) if u]
            question_image_first = bool(crop_urls)
            missing_pages = missing_crop_pages(q, crop_figures) if question_image_first else []
            image_missing = bool(wants_crop and not crop_urls)

            # Never shuffle labels when the printed choices live in the image,
            # even if this particular exam was otherwise configured as text-first.
            options_list = list(q.options.all())
            if exam.shuffle_options and not wants_crop:
                random.shuffle(options_list)
            else:
                options_list.sort(key=lambda o: (o.option_key or "", o.id))

            sanitized_options = []
            for opt in options_list:
                option_images = [u for u in (figure_url(f) for f in opt.figures.all()) if u]
                if not private_images and opt.image:
                    option_images = [opt.image.url] + option_images
                sanitized_options.append(
                    {
                        "id": opt.id,
                        "key": opt.option_key,
                        "text": opt.option_text,
                        "image_url": option_images[0] if option_images else None,
                        "image_urls": option_images,
                    }
                )

            # Label original source snapshots separately from diagrams. They can
            # include continuation or another language even in image-first mode;
            # private files must continue to use the owner-checked stream.
            snapshot_order = {"stem-source": 0, "table-source": 1, "parallel-source": 2, "option-source": 3}
            question_figures = [f for f in all_q_figures if f.option_id is None and f.source != "question_crop"]
            diagram_figures = [f for f in question_figures if f.source not in snapshot_order]
            source_figures = [f for f in question_figures if f.source in snapshot_order and figure_url(f)]
            source_figures.sort(key=lambda f: (snapshot_order[f.source], f.page_number, f.order, f.pk))
            source_images = [{"url": figure_url(f), "kind": f.source} for f in source_figures]
            if exam.is_private_practice:
                question_images = ([reverse("questions:practice_bank_image", args=[q.pk])] if q.private_image else []) + [
                    u for u in (figure_url(f) for f in diagram_figures) if u
                ]
            elif exam.is_classroom_only:
                question_images = ([reverse("exams:classroom_attempt_image", args=[attempt.attempt_uuid, q.pk])] if q.private_image else []) + [
                    u for u in (figure_url(f) for f in diagram_figures) if u
                ]
            elif is_series:
                question_images = ([reverse("exams:series_attempt_image", args=[attempt.attempt_uuid, q.pk])] if q.private_image else []) + [
                    u for u in (figure_url(f) for f in diagram_figures) if u
                ]
            else:
                question_images = ([q.image.url] if q.image else []) + [f.image.url for f in diagram_figures if f.image]

            section_name = eq.section or "General"
            sections_map[section_name] = sections_map.get(section_name, 0) + 1
            section_entries.append((resp.order, section_name))

            questions_payload.append(
                {
                    "response_id": resp.id,
                    "question_id": eq.id,
                    "order": resp.order,
                    "section": section_name,
                    "question_text": q.question_text,
                    "tables": q.tables,
                    "image_first": question_image_first,
                    "crop_urls": crop_urls,
                    "missing_crop_pages": missing_pages,
                    "original_image_missing": image_missing,
                    "image_url": question_images[0] if question_images else None,
                    "image_urls": question_images,
                    "source_images": source_images,
                    "positive_marks": float(eq.positive_marks),
                    "negative_marks": float(eq.negative_marks),
                    "question_type": q.question_type,
                    # Input grammar of this paper (JEE Main: whole numbers only).
                    "answer_format": exam.answer_format,
                    "decimal_places": exam.decimal_places,
                    "multi_scoring_mode": q.multi_scoring_mode,
                    "partial_credit_per_choice": str(q.partial_credit_per_choice),
                    # Only the candidate's own response, never a key.
                    "selected_option_id": resp.selected_option_id if q.question_type == "mcq_single" else None,
                    "legacy_selection": bool(q.question_type != "mcq_single" and resp.selected_option_id),
                    "selected_option_ids": resp.selected_option_ids,
                    "numerical_response": str(resp.numerical_response) if resp.numerical_response is not None else "",
                    "is_marked_for_review": resp.is_marked_for_review,
                    "is_visited": resp.is_visited,
                    "palette_status": resp.palette_status,
                    "time_spent": resp.time_spent_seconds,
                    "options": sanitized_options,
                }
            )

        # Find initial question index (last active question or 0)
        initial_index = 0
        if attempt.last_active_question_id:
            for idx, q_data in enumerate(questions_payload):
                if q_data["question_id"] == attempt.last_active_question_id:
                    initial_index = idx
                    break

        # Subject blocks for the palette (Physics 1-45, Chemistry 46-90,
        # Biology 91-180). Empty for a single-subject paper, which keeps the
        # plain grid it has always had.
        palette_blocks = palette_sections(exam, section_entries)

        context = {
            "attempt": attempt,
            "exam": exam,
            "questions_json": json.dumps(questions_payload),
            "questions_data": questions_payload,
            "sections": list(sections_map.keys()),
            "palette_sections": palette_blocks,
            "palette_sections_json": json.dumps(palette_blocks),
            "subject_colours_json": json.dumps(SUBJECT_COLOURS),
            "initial_index": initial_index,
            "remaining_seconds": attempt.remaining_seconds,
            "total_questions": len(questions_payload),
            "answered_count": attempt.answered_count,
            "not_answered_count": attempt.not_answered_count,
            "marked_review_count": attempt.marked_review_count,
            "not_visited_count": attempt.not_visited_count,
            # Strict Exam Mode: server-authoritative so a refresh resumes the
            # count and the original timer, never resetting either.
            "strict_mode": exam.strict_exam_mode,
            "tab_switch_count": attempt.tab_switch_warnings,
            "tab_switch_limit": STRICT_TAB_SWITCH_LIMIT,
            "is_series": is_series,
        }
        response = render(request, "exams/exam_session.html", context)
        # Every live test contains account-scoped responses and unreleased
        # question content, including ordinary exams and paid series.
        patch_cache_control(response, private=True, no_store=True)
        return response


class ExamSaveAnswerView(ActiveUserRequiredMixin, View):
    """
    Real-time AJAX endpoint for saving answers, clearing selections,
    marking questions for review, and tracking time spent.
    Enforces server-authoritative timer and prevents changes after expiry or submission.
    """

    def post(self, request, attempt_uuid):
        # Load the exam outside the write transaction. On SQLite a lazy exam
        # read inside that transaction would create a read snapshot before the
        # writer lock and can make a concurrent save/submit fail immediately.
        attempt = get_object_or_404(ExamAttempt.objects.select_related("exam"), attempt_uuid=attempt_uuid)

        # Strict security check
        if attempt.student != request.user:
            return JsonResponse({"error": "Forbidden: Session ownership mismatch."}, status=403)

        # Server-authoritative timer check
        if attempt.is_expired or attempt.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
            attempt.auto_timeout_if_expired()
            return JsonResponse(
                {
                    "status": "expired",
                    "message": "Your examination session time has expired.",
                    "redirect_url": reverse("exams:exam_completed", kwargs={"attempt_uuid": attempt.attempt_uuid}),
                },
                status=200,
            )

        try:
            data = json.loads(request.body)
        except (ValueError, TypeError):
            return JsonResponse({"error": "Invalid JSON payload."}, status=400)

        if not isinstance(data, dict):
            return JsonResponse({"error": "Invalid JSON payload."}, status=400)
        action = data.get("action", "save_next")  # save_next, clear, mark_review, navigate
        if action not in ("save_next", "clear", "mark_review", "navigate"):
            return JsonResponse({"error": "Invalid answer action."}, status=400)
        try:
            response_id = int(data.get("response_id"))
            raw_option = data.get("selected_option_id")
            selected_option_id = int(raw_option) if raw_option not in (None, "") else None
            time_spent_delta = int(data.get("time_spent_delta", 0))
        except (ValueError, TypeError, OverflowError):
            return JsonResponse({"error": "Invalid answer or time spent."}, status=400)
        is_marked = data.get("is_marked_for_review", False)
        # All saves in a mixed typed exam must serialize with submission, even
        # when the current response happens to be a single-choice question.
        has_typed_responses = attempt.responses.filter(
            exam_question__question__question_type__in=("mcq_multiple", "numerical")).exists()
        is_series = not attempt.classroom_session_id and hasattr(attempt.exam, "series_slot")
        reliable = bool(attempt.exam.is_private_practice or attempt.classroom_session_id or has_typed_responses or is_series)

        with transaction.atomic():
            if reliable:
                if connection.vendor == "sqlite":
                    # SQLite's SELECT FOR UPDATE is a no-op; acquire a writer
                    # lock before reading even for single-choice private tests.
                    ExamAttempt.objects.filter(pk=attempt.pk).update(id=F("id"))
                # Lock the attempt, not the joined exam, so a start or
                # classroom end operation cannot take the locks in reverse order.
                attempt = ExamAttempt.objects.select_for_update(of=("self",)).select_related("exam").get(pk=attempt.pk)
                if attempt.is_expired or attempt.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
                    if attempt.status == ExamAttempt.AttemptStatus.IN_PROGRESS and attempt.is_expired:
                        attempt.submit_attempt(is_timeout=True)
                    return JsonResponse({
                        "status": "expired", "message": "Your examination session time has expired.",
                        "redirect_url": reverse("exams:exam_completed", kwargs={"attempt_uuid": attempt.attempt_uuid}),
                    })
            resp = (
                ExamResponse.objects.select_for_update()
                .filter(id=response_id, attempt=attempt)
                .first()
            )
            if not resp:
                return JsonResponse({"error": "Response record not found."}, status=404)

            kind = resp.exam_question.question.question_type
            is_typed = kind in ("mcq_multiple", "numerical")
            if is_typed:
                from .typed_responses import apply_typed_response
                legacy_client = (selected_option_id is not None and action != "clear"
                                 and "selected_option_ids" not in data and "numerical_response" not in data)
                if legacy_client:
                    # Older clients sent one FK for every type. Preserve that
                    # response, but never reinterpret it as a confirmed set/value.
                    from apps.questions.models import QuestionOption
                    valid_opt = QuestionOption.objects.filter(id=selected_option_id, question=resp.exam_question.question).first()
                    if not valid_opt:
                        return JsonResponse({"error": "Invalid option for this question."}, status=400)
                    resp.selected_option = valid_opt
                    resp.selected_option_ids = []
                    resp.numerical_response = None
                else:
                    if selected_option_id is not None and action != "clear":
                        return JsonResponse({"error": "Use the response field for this question type."}, status=400)
                    try:
                        apply_typed_response(resp, data, clear=action == "clear")
                    except ValidationError as exc:
                        return JsonResponse({"error": exc.messages[0]}, status=400)
            else:
                if selected_option_id is not None and action != "clear":
                    from apps.questions.models import QuestionOption
                    valid_opt = QuestionOption.objects.filter(id=selected_option_id, question=resp.exam_question.question).first()
                    if not valid_opt:
                        return JsonResponse({"error": "Invalid option for this question."}, status=400)
                else:
                    valid_opt = None
                if action == "clear":
                    resp.selected_option = None
                elif action == "mark_review":
                    if selected_option_id is not None or reliable:
                        resp.selected_option = valid_opt
                elif selected_option_id is not None:
                    resp.selected_option = valid_opt
                elif action == "save_next":
                    resp.selected_option = None

            resp.is_visited = True
            if action == "clear":
                resp.is_marked_for_review = False
            elif action == "mark_review":
                resp.is_marked_for_review = True
            else:
                resp.is_marked_for_review = bool(is_marked)

            # Accumulate time spent
            if time_spent_delta > 0:
                resp.time_spent_seconds += min(time_spent_delta, 600)

            resp.save()

            # Update candidate's last active question
            attempt.last_active_question = resp.exam_question
            attempt.save(update_fields=["last_active_question"])

        return JsonResponse(
            {
                "status": "success",
                "response_id": resp.id,
                "palette_status": resp.palette_status,
                "selected_option_id": resp.selected_option_id,
                "selected_option_ids": resp.selected_option_ids,
                "numerical_response": str(resp.numerical_response) if resp.numerical_response is not None else "",
                "is_marked_for_review": resp.is_marked_for_review,
                "remaining_seconds": attempt.remaining_seconds,
                "counters": {
                    "answered": attempt.answered_count,
                    "not_answered": attempt.not_answered_count,
                    "marked_review": attempt.marked_review_count,
                    "not_visited": attempt.not_visited_count,
                },
            }
        )


class ExamSyncStatusView(ActiveUserRequiredMixin, View):
    """
    Heartbeat and timer synchronization endpoint.
    Keeps client countdown in sync with authoritative server time.
    Detects timeout independently of client browser activity.
    """

    def get(self, request, attempt_uuid):
        attempt = get_object_or_404(ExamAttempt, attempt_uuid=attempt_uuid)

        if attempt.student != request.user:
            return JsonResponse({"error": "Forbidden"}, status=403)

        if attempt.is_expired or attempt.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
            attempt.auto_timeout_if_expired()
            return JsonResponse(
                {
                    "status": "expired",
                    "redirect_url": reverse("exams:exam_completed", kwargs={"attempt_uuid": attempt.attempt_uuid}),
                }
            )

        return JsonResponse(
            {
                "status": "active",
                "remaining_seconds": attempt.remaining_seconds,
                "server_time": timezone.now().isoformat(),
                "counters": {
                    "answered": attempt.answered_count,
                    "not_answered": attempt.not_answered_count,
                    "marked_review": attempt.marked_review_count,
                    "not_visited": attempt.not_visited_count,
                },
            }
        )


# Strict Exam Mode allows three disclosed warnings; the 4th distinct page-switch
# episode ends the attempt for security review.
STRICT_TAB_SWITCH_LIMIT = 3


class ExamSecurityLogView(ActiveUserRequiredMixin, View):
    """Records anti-cheating signals as an audit trail / deterrent.

    Two distinct responsibilities, kept separate:
    - A MIXED deterrent counter (`anti_cheat_warnings`) for blur, copy, fullscreen
      exit, right-click, etc. These never end an attempt.
    - In Strict Exam Mode, a dedicated, server-authoritative, idempotent count of
      distinct page-switch (visible->hidden) episodes (`tab_switch_warnings`). The
      4th distinct episode ends the attempt. Duplicate/delayed reports of the same
      episode (same client_event_id) are counted once; races with submit/timeout
      are serialized with select_for_update and are safe.
    """

    def post(self, request, attempt_uuid):
        attempt = get_object_or_404(ExamAttempt.objects.select_related("exam"), attempt_uuid=attempt_uuid)

        if attempt.student != request.user:
            return JsonResponse({"error": "Forbidden"}, status=403)

        if attempt.is_expired:
            attempt.auto_timeout_if_expired()
        if attempt.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
            # Already submitted / timed out / terminated: accept nothing further.
            return JsonResponse({"status": "ignored", "attempt_status": attempt.status}, status=200)

        try:
            data = json.loads(request.body)
        except (ValueError, TypeError):
            return JsonResponse({"error": "Invalid payload"}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({"error": "Invalid payload"}, status=400)

        event_type = data.get("event_type", "WINDOW_BLUR")
        details = str(data.get("details", ""))[:250]
        client_event_id = str(data.get("client_event_id", ""))[:64]

        valid_events = [choice[0] for choice in ExamSecurityLog.EventType.choices]
        if event_type not in valid_events:
            event_type = ExamSecurityLog.EventType.WINDOW_BLUR

        if event_type == ExamSecurityLog.EventType.TAB_SWITCH:
            return self._handle_tab_switch(attempt, client_event_id, details)

        # Non-counting deterrent telemetry (blur, fullscreen exit, copy, etc.).
        with transaction.atomic():
            if attempt.classroom_session_id and connection.vendor == "sqlite":
                ExamAttempt.objects.filter(pk=attempt.pk).update(id=F("id"))
            locked = ExamAttempt.objects.select_for_update(of=("self",)).select_related("exam").get(pk=attempt.pk)
            if locked.status == ExamAttempt.AttemptStatus.IN_PROGRESS and locked.is_expired:
                locked.submit_attempt(is_timeout=True)
            if locked.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
                return JsonResponse({"status": "ignored", "attempt_status": locked.status}, status=200)
            locked.anti_cheat_warnings += 1
            locked.save(update_fields=["anti_cheat_warnings"])
            ExamSecurityLog.objects.create(attempt=locked, event_type=event_type, details=details)
            mixed = locked.anti_cheat_warnings
        return JsonResponse({"status": "recorded", "event_type": event_type, "warning_count": mixed})

    def _handle_tab_switch(self, attempt, client_event_id, details):
        strict = attempt.exam.strict_exam_mode
        with transaction.atomic():
            if attempt.classroom_session_id and connection.vendor == "sqlite":
                ExamAttempt.objects.filter(pk=attempt.pk).update(id=F("id"))
            locked = ExamAttempt.objects.select_for_update(of=("self",)).select_related("exam").get(pk=attempt.pk)
            if locked.status == ExamAttempt.AttemptStatus.IN_PROGRESS and locked.is_expired:
                locked.submit_attempt(is_timeout=True)
            if locked.status != ExamAttempt.AttemptStatus.IN_PROGRESS:
                return JsonResponse({"status": "ignored", "attempt_status": locked.status}, status=200)

            # Idempotent per episode: a duplicate/delayed report with the same
            # client_event_id creates nothing and does not advance the count.
            if client_event_id:
                _, created = ExamSecurityLog.objects.get_or_create(
                    attempt=locked, client_event_id=client_event_id,
                    defaults={"event_type": ExamSecurityLog.EventType.TAB_SWITCH, "details": details},
                )
            else:
                ExamSecurityLog.objects.create(
                    attempt=locked, event_type=ExamSecurityLog.EventType.TAB_SWITCH, details=details)
                created = True

            if created:
                if strict:
                    locked.tab_switch_warnings += 1
                    locked.save(update_fields=["tab_switch_warnings"])
                else:
                    locked.anti_cheat_warnings += 1
                    locked.save(update_fields=["anti_cheat_warnings"])

            count = locked.tab_switch_warnings
            mixed = locked.anti_cheat_warnings
            terminated = strict and count > STRICT_TAB_SWITCH_LIMIT and locked.terminate_for_security(
                reason="Strict Exam Mode page-switch limit exceeded")

        if not strict:
            return JsonResponse({"status": "recorded" if created else "duplicate",
                                 "event_type": "TAB_SWITCH", "counts_toward_termination": False,
                                 "warning_count": mixed})

        if terminated or locked.status == ExamAttempt.AttemptStatus.TERMINATED:
            return JsonResponse({
                "status": "terminated", "tab_switch_count": count, "limit": STRICT_TAB_SWITCH_LIMIT,
                "message": "Your attempt has ended for security review. Saved answers are preserved.",
                "redirect_url": reverse("exams:exam_completed", kwargs={"attempt_uuid": attempt.attempt_uuid}),
            }, status=200)

        remaining = max(0, STRICT_TAB_SWITCH_LIMIT - count)
        if count >= STRICT_TAB_SWITCH_LIMIT:
            message = f"Warning {count} of {STRICT_TAB_SWITCH_LIMIT}. The next page switch will end your attempt."
        else:
            message = f"Warning {count} of {STRICT_TAB_SWITCH_LIMIT}. Stay on this page or your attempt may end."
        return JsonResponse({
            "status": "warning" if created else "duplicate", "tab_switch_count": count,
            "limit": STRICT_TAB_SWITCH_LIMIT, "remaining": remaining,
            "final_warning": count >= STRICT_TAB_SWITCH_LIMIT, "message": message,
        })


class ExamSubmitView(ActiveUserRequiredMixin, View):
    """
    Submits examination attempt atomically and evaluates candidate score.
    Prevents duplicate submissions via database locking.
    """

    def post(self, request, attempt_uuid):
        attempt = get_object_or_404(ExamAttempt, attempt_uuid=attempt_uuid)

        if attempt.student != request.user:
            raise PermissionDenied("You do not have permission to submit this examination.")

        data = {}
        is_timeout = False
        has_typed_responses = attempt.responses.filter(
            exam_question__question__question_type__in=("mcq_multiple", "numerical")).exists()
        is_series = not attempt.classroom_session_id and hasattr(attempt.exam, "series_slot")
        reliable = bool(attempt.classroom_session_id or attempt.exam.is_private_practice or has_typed_responses or is_series)
        if request.content_type == "application/json":
            try:
                parsed = json.loads(request.body)
            except (ValueError, TypeError):
                parsed = None
            if not isinstance(parsed, dict):
                if reliable:
                    # Never turn a malformed final-answer payload into a
                    # successful submission with missing data.
                    return JsonResponse({"error": "Invalid submission payload."}, status=400)
            else:
                data = parsed
                if reliable and not isinstance(data.get("is_timeout", False), bool):
                    return JsonResponse({"error": "Invalid timeout flag."}, status=400)
                is_timeout = bool(data.get("is_timeout", False))
        else:
            is_timeout = request.POST.get("is_timeout") == "true"

        with transaction.atomic():
            # Serialize reliable saves, final submit and timeouts even on
            # SQLite, which otherwise ignores SELECT FOR UPDATE.
            if reliable and connection.vendor == "sqlite":
                ExamAttempt.objects.filter(pk=attempt.pk).update(id=F("id"))
            locked_attempt = ExamAttempt.objects.select_for_update(of=("self",)).select_related("exam").get(id=attempt.id)
            if locked_attempt.status == ExamAttempt.AttemptStatus.IN_PROGRESS:
                if reliable and is_timeout and not locked_attempt.is_expired:
                    # The browser timer may round down or run fast. Only the
                    # server deadline can turn an active attempt into a timeout.
                    return JsonResponse({"status": "active", "remaining_seconds": max(1, locked_attempt.remaining_seconds)})
                if reliable and not is_timeout and not locked_attempt.is_expired and "last_response" in data:
                    # Save the final visible answer and its time atomically with
                    # submission; a browser callback after expiry is never accepted.
                    from apps.questions.models import QuestionOption
                    last = data["last_response"]
                    if not isinstance(last, dict):
                        return JsonResponse({"error": "Invalid final answer."}, status=400)
                    try:
                        response_id = int(last.get("response_id"))
                        selected_id = int(last["selected_option_id"]) if last.get("selected_option_id") is not None else None
                    except (TypeError, ValueError, OverflowError):
                        return JsonResponse({"error": "Invalid final answer."}, status=400)
                    response = ExamResponse.objects.select_for_update().filter(
                        pk=response_id, attempt=locked_attempt).first()
                    if not response:
                        return JsonResponse({"error": "Final response not found."}, status=400)
                    if response.exam_question.question.question_type in ("mcq_multiple", "numerical"):
                        from .typed_responses import apply_typed_response
                        if selected_id is not None:
                            return JsonResponse({"error": "Invalid final answer for this question type."}, status=400)
                        try:
                            apply_typed_response(response, last)
                        except ValidationError as exc:
                            return JsonResponse({"error": exc.messages[0]}, status=400)
                    elif selected_id is not None:
                        selected = QuestionOption.objects.filter(pk=selected_id, question=response.exam_question.question).first()
                        if not selected:
                            return JsonResponse({"error": "Invalid final option."}, status=400)
                        response.selected_option = selected
                    else:
                        response.selected_option = None
                    try:
                        seconds = max(0, min(int(last.get("time_spent_delta", 0)), 600))
                    except (TypeError, ValueError, OverflowError):
                        return JsonResponse({"error": "Invalid final time."}, status=400)
                    response.time_spent_seconds += seconds
                    response.is_visited = True
                    response.is_marked_for_review = bool(last.get("is_marked_for_review", False))
                    response.save(update_fields=["selected_option", "selected_option_ids", "numerical_response",
                                                 "time_spent_seconds", "is_visited", "is_marked_for_review"])
                locked_attempt.submit_attempt(is_timeout=is_timeout or (reliable and locked_attempt.is_expired))

                if locked_attempt.classroom_session_id:
                    log_audit(request.user, "CLASSROOM_ATTEMPT_SUBMITTED",
                              f"Submitted classroom attempt #{locked_attempt.pk}.", request=request)
                elif not locked_attempt.exam.is_private_practice:
                    log_audit(
                        request.user,
                        "EXAM_SESSION_SUBMITTED",
                        f"Candidate submitted exam '{locked_attempt.exam.title}' (Score: {locked_attempt.score_obtained}/{locked_attempt.total_marks})",
                        request=request,
                    )

        completed_url = reverse("exams:exam_completed", kwargs={"attempt_uuid": attempt.attempt_uuid})

        if request.headers.get("x-requested-with") == "XMLHttpRequest" or "application/json" in request.headers.get("Content-Type", ""):
            return JsonResponse({"status": "submitted", "redirect_url": completed_url})

        return redirect("exams:exam_completed", attempt_uuid=attempt.attempt_uuid)


class ExamCompletedView(ActiveUserRequiredMixin, DetailView):
    """
    Post-submission summary and verification screen.
    Displays completion status, time taken, question breakdown,
    and immediate score/result if configured by the institution.
    """

    model = ExamAttempt
    template_name = "exams/exam_completed.html"
    context_object_name = "attempt"
    slug_field = "attempt_uuid"
    slug_url_kwarg = "attempt_uuid"

    def get_object(self, queryset=None):
        attempt = super().get_object(queryset)
        if attempt.student != self.request.user:
            raise PermissionDenied("You cannot view another student's examination result.")

        # If accessed while still in progress and expired, auto-submit
        if attempt.status == ExamAttempt.AttemptStatus.IN_PROGRESS and attempt.is_expired:
            attempt.auto_timeout_if_expired()

        return attempt

    def get(self, request, *args, **kwargs):
        attempt = self.get_object()
        if attempt.status == ExamAttempt.AttemptStatus.IN_PROGRESS:
            # Never show a successful-submission screen for a live attempt.
            return redirect("exams:exam_session", attempt_uuid=attempt.attempt_uuid)
        if attempt.is_preview:
            # A founder's trial run is not a candidate result. Return to the
            # studio instead of a student result screen so it is never mistaken
            # for a graded paper.
            slot = getattr(attempt.exam, "series_slot", None)
            if slot:
                return redirect("founder:admin_slot_preview",
                                series_pk=slot.series_id, slot_pk=slot.pk)
            return redirect("founder:admin_series")
        response = super().get(request, *args, **kwargs)
        if attempt.exam.is_private_practice or attempt.classroom_session_id or hasattr(attempt.exam, "series_slot"):
            patch_cache_control(response, private=True, no_store=True)
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attempt = self.object
        exam = attempt.exam
        is_series = not attempt.classroom_session_id and hasattr(exam, "series_slot")

        context.update(
            {
                "exam": exam,
                "is_series": is_series,
                "total_questions": attempt.total_questions_count,
                "answered_count": attempt.answered_count,
                "unanswered_count": attempt.total_questions_count - attempt.answered_count,
                "marked_review_count": attempt.marked_review_count,
                "time_taken_minutes": round(attempt.time_taken_seconds / 60, 1),
                "show_results": (attempt.classroom_session.student_results_visible if attempt.classroom_session_id
                                 else (exam.show_result_immediately or is_series) and not exam.is_private_practice),
            }
        )
        if (attempt.classroom_session_id and context["show_results"]) or is_series or exam.is_private_practice:
            from .classroom_results import classroom_result_summary
            context["classroom_summary"] = classroom_result_summary(attempt)
        elif context["show_results"] and attempt.has_ungraded_keys:
            from .pdf_key_results import partial_pdf_result_summary
            context["partial_summary"] = partial_pdf_result_summary(attempt)
        return context

