"""Founder workspace views: step-up verification, series authoring,
payments, activity and audit. All mutation paths require founder step-up
and are guarded by account and series row locks."""
import uuid
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import OperationalError, connection, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.accounts.models import User
from apps.exams.models import ClassroomActivation, ClassroomSession, ExamAttempt, ExamSecurityLog, TestSeries
from apps.exams.series import series_keys_confirmed, slot_ready
from apps.payments.comp_access import DURATIONS as ACCESS_DURATIONS
from apps.payments.comp_access import AccessError, grant as grant_series_access, revoke as revoke_series_access
from apps.payments.models import (Checkout, CreditGrant, CreditUse, PackCheckout, PackPayment,
                                  PackRefund, Payment, Refund, SeriesAccess)
from apps.payments.packs import PRODUCTS
from apps.questions.models import QuestionPaperUpload
from .founder_metrics import CAPTURED, finance_summary, overview_data
from .founder_security import (FounderConfigurationError, FounderRequiredMixin, SESSION_KEY,
                               founder_audit, lock_founder_for_write, verify_step_up)
from .models import ActivityTrackingState, AuditLog, LoginEvent


def page(queryset, request, parameter, size=20):
    return Paginator(queryset, size).get_page(request.GET.get(parameter, 1))


def founder_context(section, **values):
    return {"section": section, "now": timezone.now(), **values}


class FounderVerifyView(FounderRequiredMixin, View):
    require_step_up = False

    def get(self, request):
        if self.founder_unlocked:
            return redirect("founder:overview")
        locked = self.founder_access.locked_until
        return render(request, "founder/verify.html", founder_context(
            "verify", locked_until=locked if locked and locked > timezone.now() else None))

    def post(self, request):
        if self.founder_unlocked:
            return redirect("founder:overview")
        try:
            ok, retry = verify_step_up(request, request.POST.get("password", ""), request.POST.get("code", ""))
        except FounderConfigurationError:
            return HttpResponse("Founder authentication is unavailable. Check the server configuration.", status=503)
        except OperationalError as exc:
            if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                raise
            response = HttpResponse("Verification is busy. Please try again shortly.", status=503)
            response["Retry-After"] = "1"
            return response
        if ok:
            return redirect("founder:overview")
        response = render(request, "founder/verify.html", founder_context(
            "verify", error="Verification was not accepted. Check your password and use a fresh authenticator code.",
            retry=retry), status=429 if retry else 200)
        if retry:
            response["Retry-After"] = str(retry)
        return response


class FounderLockView(FounderRequiredMixin, View):
    require_step_up = False

    def post(self, request):
        if request.session.pop(SESSION_KEY, None):
            founder_audit(request.user, "FOUNDER_LOCKED", "Founder workspace was locked in this session.")
        return redirect("founder:verify")


class FounderOverviewView(FounderRequiredMixin, View):
    def get(self, request):
        founder_audit(request.user, "FOUNDER_OVERVIEW_VIEWED", "Opened the founder overview.")
        return render(request, "founder/overview.html", founder_context("overview", **overview_data()))


class FounderAccountsView(FounderRequiredMixin, View):
    def get(self, request):
        founder_audit(request.user, "FOUNDER_ACCOUNTS_VIEWED", "Opened the account directory.")
        role = request.GET.get("role", "")
        if role not in ("", *User.Roles.values):
            role = ""
        users = User.objects.order_by("-date_joined", "-pk")
        if role:
            users = users.filter(role=role)
        return render(request, "founder/accounts.html", founder_context(
            "accounts", users=page(users, request, "page", 25), role=role, roles=User.Roles.choices,
            search_mode=False))

    def post(self, request):
        # Search terms are not put into the URL or the audit trail.
        query = request.POST.get("q", "").strip()
        founder_audit(request.user, "FOUNDER_ACCOUNT_SEARCH", "Searched the account directory; search terms are not recorded.")
        if not 2 <= len(query) <= 120:
            return render(request, "founder/accounts.html", founder_context(
                "accounts", roles=User.Roles.choices, search_mode=True, search_error="Enter 2–120 characters to search.", results=[]))
        condition = (Q(username__icontains=query) | Q(email__icontains=query)
                     | Q(first_name__icontains=query) | Q(last_name__icontains=query))
        if query.isascii() and query.isdecimal() and len(query) <= 18:
            condition |= Q(pk=int(query))
        results = list(User.objects.filter(condition).order_by("-date_joined", "-pk")[:51])
        return render(request, "founder/accounts.html", founder_context(
            "accounts", roles=User.Roles.choices, search_mode=True, results=results[:50], more_results=len(results) > 50))


def attempt_kind(attempt):
    if attempt.classroom_session_id:
        return "Classroom"
    if attempt.exam.is_private_practice:
        return "Private practice"
    if getattr(attempt.exam, "series_slot", None):
        return "Test series"
    return "Other / institutional"


class FounderAccountDetailView(FounderRequiredMixin, View):
    def get(self, request, pk):
        account = get_object_or_404(User, pk=pk)
        founder_audit(request.user, "FOUNDER_ACCOUNT_VIEWED", f"Opened support metadata for account #{account.pk}.")
        attempts = page(ExamAttempt.objects.filter(student=account).select_related(
            "exam", "exam__series_slot").order_by("-started_at", "-pk"), request, "attempt_page")
        for attempt in attempts:
            attempt.founder_kind = attempt_kind(attempt)
        grants = page(CreditGrant.objects.filter(user=account).select_related("checkout").order_by("-created_at", "-pk"), request, "grant_page")
        uses = page(CreditUse.objects.filter(user=account).select_related("grant").order_by("-created_at", "-pk"),
                    request, "use_page")
        logins = page(LoginEvent.objects.filter(user=account).order_by("-occurred_at", "-pk"), request, "login_page")
        papers = page(QuestionPaperUpload.objects.filter(uploaded_by=account).order_by("-created_at", "-pk"),
                      request, "paper_page")
        activations = page(ClassroomActivation.objects.filter(teacher=account).select_related("credit_use", "credit_use__grant")
                           .annotate(session_count=Count("sessions", distinct=True)).order_by("-starts_at", "-pk"),
                           request, "activation_page")
        classrooms = page(ClassroomSession.objects.filter(teacher=account)
                          .annotate(participant_count=Count("participants", distinct=True),
                                    attempt_count=Count("attempts", distinct=True))
                          .order_by("-created_at", "-pk"), request, "classroom_page")
        access_rows = SeriesAccess.objects.filter(user=account).select_related("series", "granted_by", "revoked_by")
        return render(request, "founder/account_detail.html", founder_context(
            "accounts", account=account, attempts=attempts, grants=grants, uses=uses, logins=logins,
            papers=papers, activations=activations, classrooms=classrooms,
            series_access=access_rows,
            series_options=series_options_for(account),
            access_reasons=SeriesAccess.Reason.choices, access_durations=ACCESS_DURATIONS,
            money=finance_summary(account), tracking=ActivityTrackingState.objects.filter(pk="sign_in").first()))


class FounderAccountVerifyView(FounderRequiredMixin, View):
    """Confirm an address without an inbox, when a student cannot receive mail.

    A verification email can be lost to a spam filter, a corporate mailbox or a
    typo the student cannot correct alone. Support needs one audited action
    instead of asking the student to try again for a week.
    """

    def post(self, request, pk):
        with transaction.atomic():
            user = lock_founder_for_write(request)
            account = get_object_or_404(User.objects.select_for_update(), pk=pk)
            if account.is_verified:
                messages.info(request, f"Account #{account.pk} is already marked verified.")
            else:
                account.is_verified = True
                account.verification_token = uuid.uuid4()
                account.save(update_fields=["is_verified", "verification_token"])
                founder_audit(user, "FOUNDER_ACCOUNT_EMAIL_VERIFIED",
                              f"Marked the email of account #{account.pk} verified without an inbox check.")
                messages.success(request, f"Account #{account.pk} is now marked verified. The student can sign in and start work.")
        return redirect("founder:account_detail", pk=pk)


def series_options_for(account):
    """Only the series this student could actually see, so a wrong pick is rare."""
    if account.role != "STUDENT":
        return []
    options = TestSeries.objects.order_by("track", "title", "pk")
    if account.exam_track:
        options = options.filter(track=account.exam_track)
    return options


def _positive_int(value):
    value = str(value or "").strip()
    if not value.isascii() or not value.isdecimal() or len(value) > 18:
        return None
    number = int(value)
    return number if number > 0 else None


def resolve_student_account(value):
    """Find exactly one student from a username, an email or an account number."""
    value = (value or "").strip()
    if not value or len(value) > 150:
        raise AccessError("Enter the student's username, email address or account number.")
    query = Q(username__iexact=value) | Q(email__iexact=value)
    number = _positive_int(value)
    if number:
        query |= Q(pk=number)
    matches = list(User.objects.filter(query)[:2])
    if not matches:
        raise AccessError("No account matches that username, email address or number.")
    if len(matches) > 1:
        raise AccessError("More than one account matches. Use the exact username or the account number.")
    return matches[0]


def _access_audit(actor, action, access):
    end = "no expiry" if access.expires_at is None else access.expires_at.date().isoformat()
    founder_audit(actor, action,
                  f"Series #{access.series_id} for account #{access.user_id} ({access.reason}, {end}).")


class FounderAccountSeriesAccessView(FounderRequiredMixin, View):
    """Give one paid series to one student, or take it back, without a payment.

    A complimentary grant is never a checkout, payment or credit grant, so it can
    never appear as revenue. Every change is audited with who, why and until when.
    """

    def post(self, request, pk):
        action = request.POST.get("action", "grant")
        try:
            with transaction.atomic():
                actor = lock_founder_for_write(request)
                account = get_object_or_404(User.objects.select_for_update(), pk=pk)
                if action == "grant":
                    series_id = _positive_int(request.POST.get("series"))
                    if not series_id:
                        raise AccessError("Choose the series to open for this student.")
                    series = get_object_or_404(TestSeries, pk=series_id)
                    access = grant_series_access(
                        account, series, granted_by=actor,
                        reason=request.POST.get("reason", ""),
                        note=request.POST.get("note", ""),
                        duration=request.POST.get("duration", "lifetime"))
                    _access_audit(actor, "FOUNDER_SERIES_ACCESS_GRANTED", access)
                    messages.success(request, f"{series.title} is open for account #{account.pk}. No payment was recorded.")
                elif action == "revoke":
                    access_id = _positive_int(request.POST.get("access"))
                    if not access_id:
                        raise AccessError("That access record could not be found.")
                    access = get_object_or_404(SeriesAccess.objects.select_for_update(), pk=access_id, user=account)
                    revoke_series_access(access, revoked_by=actor, note=request.POST.get("note", ""))
                    _access_audit(actor, "FOUNDER_SERIES_ACCESS_REVOKED", access)
                    messages.success(request, "Access revoked. Attempts, results and review pages already recorded are untouched.")
                else:
                    raise Http404()
        except AccessError as error:
            messages.error(request, str(error))
        return redirect("founder:account_detail", pk=pk)


class FounderSeriesAccessView(FounderRequiredMixin, View):
    """The same grant, started from the series instead of the account."""

    def post(self, request, pk):
        action = request.POST.get("action", "grant")
        try:
            with transaction.atomic():
                actor = lock_founder_for_write(request)
                series = get_object_or_404(TestSeries.objects.select_for_update(), pk=pk)
                if action == "grant":
                    account = resolve_student_account(request.POST.get("student", ""))
                    access = grant_series_access(
                        account, series, granted_by=actor,
                        reason=request.POST.get("reason", ""),
                        note=request.POST.get("note", ""),
                        duration=request.POST.get("duration", "lifetime"))
                    _access_audit(actor, "FOUNDER_SERIES_ACCESS_GRANTED", access)
                    messages.success(request, f"{series.title} is open for {account.username}. No payment was recorded.")
                elif action == "revoke":
                    access_id = _positive_int(request.POST.get("access"))
                    if not access_id:
                        raise AccessError("That access record could not be found.")
                    access = get_object_or_404(SeriesAccess.objects.select_for_update(), pk=access_id, series=series)
                    revoke_series_access(access, revoked_by=actor, note=request.POST.get("note", ""))
                    _access_audit(actor, "FOUNDER_SERIES_ACCESS_REVOKED", access)
                    messages.success(request, "Access revoked. Attempts, results and review pages already recorded are untouched.")
                else:
                    raise Http404()
        except AccessError as error:
            messages.error(request, str(error))
        return redirect("founder:series_detail", pk=pk)


class FounderPaymentsView(FounderRequiredMixin, View):
    def get(self, request):
        value = request.GET.get("account", "")
        account = None
        if value:
            if not value.isascii() or not value.isdecimal() or len(value) > 18:
                raise Http404()
            account = get_object_or_404(User, pk=int(value))
        description = f"Opened payment and credit records for account #{account.pk}." if account else "Opened the payment and credit ledger."
        founder_audit(request.user, "FOUNDER_FINANCE_VIEWED", description)
        pack_checkouts = PackCheckout.objects.select_related("user").order_by("-created_at", "-pk")
        legacy_checkouts = Checkout.objects.select_related("user", "plan").order_by("-created_at", "-pk")
        packs = PackPayment.objects.select_related("checkout", "checkout__user").order_by("-created_at", "-pk")
        legacy = Payment.objects.select_related("checkout", "checkout__user", "checkout__plan").order_by("-captured_at", "-pk")
        pack_refunds = PackRefund.objects.select_related("payment", "payment__checkout", "payment__checkout__user").order_by("-processed_at", "-pk")
        legacy_refunds = Refund.objects.select_related("payment", "payment__checkout", "payment__checkout__user").order_by("-processed_at", "-pk")
        grants = CreditGrant.objects.select_related("user", "checkout").order_by("-created_at", "-pk")
        uses = CreditUse.objects.select_related("user", "grant").order_by("-created_at", "-pk")
        if account:
            pack_checkouts = pack_checkouts.filter(user=account)
            legacy_checkouts = legacy_checkouts.filter(user=account)
            packs = packs.filter(checkout__user=account)
            legacy = legacy.filter(checkout__user=account)
            pack_refunds = pack_refunds.filter(payment__checkout__user=account)
            legacy_refunds = legacy_refunds.filter(payment__checkout__user=account)
            grants = grants.filter(user=account)
            uses = uses.filter(user=account)
        return render(request, "founder/payments.html", founder_context(
            "payments", account=account, money=finance_summary(account),
            pack_checkouts=page(pack_checkouts, request, "pack_checkout_page"),
            legacy_checkouts=page(legacy_checkouts, request, "legacy_checkout_page"),
            packs=page(packs, request, "pack_page"), legacy=page(legacy, request, "legacy_page"),
            pack_refunds=page(pack_refunds, request, "pack_refund_page"),
            legacy_refunds=page(legacy_refunds, request, "legacy_refund_page"),
            grants=page(grants, request, "grant_page"), uses=page(uses, request, "use_page"),
            products=[product for product in PRODUCTS.values() if not product.code.startswith("series_")]))


class FounderSeriesView(FounderRequiredMixin, View):
    def get(self, request):
        founder_audit(request.user, "FOUNDER_SERIES_VIEWED", "Opened test series readiness and participation.")
        groups = []
        all_series = TestSeries.objects.annotate(assigned_count=Count("slots", filter=Q(slots__exam__isnull=False)))
        for series in all_series.order_by("track", "title", "pk"):
            # File/key readiness can be expensive; compute it on the selected
            # series detail rather than inspecting every paper in the catalog.
            attempts = ExamAttempt.objects.filter(exam__series_slot__series=series, classroom_session__isnull=True,
                                                  is_preview=False)
            purchase_filter = Q(checkout__series=series)
            if series.legacy_product:
                purchase_filter |= Q(checkout__series__isnull=True, checkout__product=series.legacy_product)
            purchases = PackPayment.objects.filter(purchase_filter, status__in=CAPTURED)
            groups.append({"series": series, "assigned": series.assigned_count, "attempts": attempts.count(),
                           "students": attempts.values("student_id").distinct().count(),
                           "buyers": purchases.values("checkout__user_id").distinct().count()})
        return render(request, "founder/series.html", founder_context("series", groups=groups))


class FounderActivityView(FounderRequiredMixin, View):
    def get(self, request):
        founder_audit(request.user, "FOUNDER_ACTIVITY_VIEWED", "Opened the recorded activity and audit history.")
        action = request.GET.get("action", "")[:80]
        audit = AuditLog.objects.select_related("user").order_by("-created_at", "-pk")
        if action:
            audit = audit.filter(action=action)
        security = ExamSecurityLog.objects.select_related("attempt", "attempt__student").order_by("-timestamp", "-pk")
        logins = LoginEvent.objects.select_related("user").order_by("-occurred_at", "-pk")
        return render(request, "founder/activity.html", founder_context(
            "activity", audit=page(audit, request, "audit_page", 25),
            security=page(security, request, "security_page"), logins=page(logins, request, "login_page"),
            actions=AuditLog.objects.order_by("action").values_list("action", flat=True).distinct(), action=action,
            tracking=ActivityTrackingState.objects.filter(pk="sign_in").first(),
            recent_security_count=ExamSecurityLog.objects.filter(
                timestamp__gte=timezone.now() - timedelta(days=7), timestamp__lte=timezone.now()).count()))
