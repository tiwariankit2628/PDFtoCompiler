"""Say exactly why a paid series is not on sale yet.

`series_on_sale` answers yes/no by combining half a dozen rules spread over the
exam, the questions, the answer keys and the slot itself. When a founder has
published a test and set a price, a bare "Not on sale yet" is useless. These
helpers repeat the same checks one by one and return the reasons in plain words,
so the founder page and `manage.py series_sale_status` can say what to fix.
"""
from django.utils import timezone

from apps.core.exam_targets import targets_for_track
from apps.questions.models import AnswerStatus, Question
from apps.exams.models import Exam
from .series import series_keys_confirmed, slot_ready, series_on_sale, slot_is_free

MAX_REASONS = 6


def _private_snapshot_problems(exam):
    """Mirror series_content_is_private(), naming the offending questions."""
    from apps.questions.models import QuestionFigure, QuestionOption
    questions = Question.objects.filter(exam_instances__exam=exam)
    if not questions.exists():
        return ["The test has no questions."]
    problems = []
    ordinary = questions.filter(is_classroom_snapshot=False).count()
    if ordinary:
        problems.append(f"{ordinary} of {questions.count()} questions are ordinary question-bank "
                        "copies, not private series snapshots.")
    practice = questions.filter(is_private_practice=True).count()
    if practice:
        problems.append(f"{practice} questions are flagged as public practice questions; a paid "
                        "series may only contain its own private copies.")
    with_public_image = questions.exclude(image="").exclude(image__isnull=True).count()
    if with_public_image:
        problems.append(f"{with_public_image} questions still point at public question-bank images.")
    option_images = QuestionOption.objects.filter(question__in=questions).exclude(image="").exclude(image__isnull=True).count()
    if option_images:
        problems.append(f"{option_images} options still point at public images.")
    figure_images = QuestionFigure.objects.filter(question__in=questions).exclude(image="").exclude(image__isnull=True).count()
    if figure_images:
        problems.append(f"{figure_images} figures still point at public images.")
    shared = (questions.exclude(exam_instances__exam=exam).distinct().count())
    if shared:
        problems.append(f"{shared} questions also belong to another test; a sold series needs "
                        "exclusive copies.")
    return problems


def _missing_private_images(exam):
    try:
        for question in Question.objects.filter(exam_instances__exam=exam).prefetch_related("figures"):
            if question.private_image and not question.private_image.storage.exists(question.private_image.name):
                return True
            for figure in question.figures.all():
                if not figure.private_image or not figure.private_image.storage.exists(figure.private_image.name):
                    return True
    except (OSError, ValueError):
        return True
    return False


def _key_problems(exam):
    from apps.exams.typed_responses import typed_key_is_gradeable
    unverified = 0
    ungradeable = 0
    items = exam.exam_questions.select_related("question").prefetch_related("question__options")
    for item in items:
        question = item.question
        options = list(question.options.all())
        if question.answer_status != AnswerStatus.MANUALLY_VERIFIED:
            unverified += 1
            continue
        if question.question_type == Question.QuestionType.MCQ_SINGLE:
            if len([option for option in options if option.is_correct]) != 1:
                ungradeable += 1
        elif question.question_type in (Question.QuestionType.MCQ_MULTIPLE, Question.QuestionType.NUMERICAL):
            if not typed_key_is_gradeable(question, options, positive=item.positive_marks,
                                          negative=item.negative_marks, key_confirmed=True):
                ungradeable += 1
        else:
            ungradeable += 1
    problems = []
    if unverified:
        problems.append(f"{unverified} answer keys are not marked as manually verified.")
    if ungradeable:
        problems.append(f"{ungradeable} questions have a key that cannot be graded automatically.")
    return problems


def slot_blockers(slot):
    """Everything that stops this slot from being sold, in reading order."""
    if not slot.exam_id:
        return ["No test is attached to this slot yet."]
    exam = slot.exam
    problems = []
    if exam.status != Exam.ExamStatus.PUBLISHED:
        problems.append(f"The test is {exam.get_status_display().lower()}, not published.")
    if exam.is_private_practice:
        problems.append("The test is flagged as a private practice paper.")
    if exam.is_classroom_only:
        problems.append("The test is classroom-only, so it cannot be sold.")
    allowed = targets_for_track(slot.series.track)
    if exam.target_type not in allowed:
        problems.append(f"The test target ({exam.target_type or 'unset'}) does not match this "
                        f"{slot.series.track.upper()} series.")
    if not exam.exam_questions.exists():
        problems.append("The test has no questions.")
    foreign = exam.exam_questions.exclude(question__target_type__in=allowed).count()
    if foreign:
        problems.append(f"{foreign} questions target a different exam track.")
    if exam.classroom_sessions.exists():
        problems.append("The test is attached to a classroom session.")
    if exam.end_time and exam.end_time <= timezone.now():
        problems.append("The test window has already ended.")
    pattern = slot.series.pattern
    if pattern is not None:
        from .patterns import exam_pattern_problems
        problems.extend(exam_pattern_problems(exam, pattern))
    problems.extend(_private_snapshot_problems(exam))
    if _missing_private_images(exam):
        problems.append("A private question image file is missing from storage.")
    if not problems:
        problems.extend(_key_problems(exam))
    else:
        key_problems = _key_problems(exam)
        if key_problems:
            problems.extend(key_problems)
    return problems


def explain_series(series):
    """A dict the founder page and the CLI can both render."""
    slots = list(series.slots.select_related("series", "exam").order_by("position"))
    paid_slots = [slot for slot in slots if not slot_is_free(slot)]
    ready_paid = [slot for slot in paid_slots if slot_ready(slot) and series_keys_confirmed(slot.exam)]
    blockers = []
    if not series.is_active:
        blockers.append("The series is in draft, so students never see it.")
    if not series.price_paise:
        blockers.append("The price is zero, so there is nothing to sell.")
    if not paid_slots:
        blockers.append("Every slot is free, so there is no paid access to sell.")
    if series.release_mode == series.ReleaseMode.INCREMENTAL:
        if paid_slots and not ready_paid:
            blockers.append("No paid test is ready yet. Under incremental release a series goes on "
                            "sale as soon as one paid test is published, private and fully keyed.")
    elif series.is_active and series.price_paise:
        from .series import series_content_complete
        if not series_content_complete(series):
            blockers.append("Under this release mode every slot (all "
                            f"{series.expected_tests}) must be published, private and fully keyed "
                            "before the series can be sold.")
    return {
        "series": series,
        "on_sale": series_on_sale(series),
        "slots": slots,
        "paid_slots": paid_slots,
        "ready_paid": ready_paid,
        "blockers": blockers,
    }


def slot_report(slot):
    problems = slot_blockers(slot)
    return {
        "slot": slot,
        "free": slot_is_free(slot),
        "ready": not problems,
        "problems": problems,
    }
