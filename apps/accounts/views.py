import logging

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.db import IntegrityError, OperationalError, connection, transaction
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import View

from .forms import (
    PasswordResetRequestForm,
    PublicRegistrationForm,
    StudentRegistrationForm,
    UserLoginForm,
    UserProfileForm,
)
from .models import User


logger = logging.getLogger(__name__)


class UserRegisterView(View):
    """
    Handles new student self-registration with instant onboarding.
    """

    template_name = "accounts/register.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard_router")
        # A public landing-page link may preselect a role, but only the two
        # public choices are accepted. The POST form remains authoritative.
        requested_role = request.GET.get("role", "").strip().upper()
        role = requested_role if requested_role in (User.Roles.STUDENT, User.Roles.TEACHER) else User.Roles.STUDENT
        form = PublicRegistrationForm(initial={"role": role})
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard_router")
        from apps.core import throttle
        limits = dict(limit_name="THROTTLE_REGISTER_LIMIT", window_name="THROTTLE_REGISTER_WINDOW",
                      default_limit=5, default_window=3600)
        if throttle.is_blocked("register", request, "", **limits):
            # A registration form is a mail-sending door: one address cannot
            # create a stream of accounts (and verification mails) in a burst.
            response = render(request, self.template_name, {
                "form": PublicRegistrationForm(),
                "throttled": True,
            }, status=429)
            response["Retry-After"] = str(
                throttle.penalise("register", request, "", **limits) or limits["default_window"])
            return response
        throttle.record_failure("register", request, "", **limits)
        form = PublicRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.verification_required = True
            user.is_verified = False
            try:
                with transaction.atomic():
                    user.save()
            except IntegrityError:
                # A concurrent Google or password registration may have taken
                # the same normalized email or username after form validation.
                form.add_error(None, "This account could not be created. Sign in if you already registered, or try a different username.")
                return render(request, self.template_name, {"form": form})
            except OperationalError as exc:
                if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                    raise
                form.add_error(None, "Registration is busy. Please try again.")
                return render(request, self.template_name, {"form": form}, status=503)
            login(request, user)
            from .verification import send_verification, status_message
            status_message(request, send_verification(user))
            return redirect("accounts:verification_pending")
        return render(request, self.template_name, {"form": form})


class UserLoginView(View):
    """
    Handles authentication with username or email.
    """

    template_name = "accounts/login.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard_router")
        form = UserLoginForm()
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard_router")
        from apps.core import throttle
        identity = (request.POST.get("username") or "").strip()[:120]
        # Limit per identity and per address: guessing one password and spraying
        # many usernames from one IP are both slowed to a stop.
        per_user = dict(limit_name="THROTTLE_LOGIN_LIMIT", window_name="THROTTLE_LOGIN_WINDOW",
                        default_limit=8, default_window=900)
        per_ip = dict(limit_name="THROTTLE_LOGIN_IP_LIMIT", window_name="THROTTLE_LOGIN_WINDOW",
                      default_limit=30, default_window=900)
        if (throttle.is_blocked("login", request, identity, **per_user)
                or throttle.is_blocked("login-ip", request, "", **per_ip)):
            wait = max(
                throttle.penalise("login", request, identity, **per_user),
                throttle.penalise("login-ip", request, "", **per_ip),
            )
            response = render(request, self.template_name, {
                "form": UserLoginForm(request=request),
                "throttled": True,
                "retry_after": wait,
            }, status=429)
            response["Retry-After"] = str(wait or per_user["default_window"])
            return response
        form = UserLoginForm(request=request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            throttle.clear("login", request, identity, **per_user)
            throttle.clear("login-ip", request, "", **per_ip)
            messages.success(request, f"Welcome back, {user.get_full_name() or user.username}!")
            next_url = request.GET.get("next")
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                return redirect(next_url)
            return redirect("core:dashboard_router")
        throttle.record_failure("login", request, identity, **per_user)
        throttle.record_failure("login-ip", request, "", **per_ip)
        # A refused sign-in leaves no trace otherwise, so "it still says wrong
        # password" cannot be checked from the server. The reason is a code and
        # the attempted identity; the password is never written anywhere.
        logger.info("Sign-in refused for %r from %s (%s)", identity,
                    request.META.get("REMOTE_ADDR", "-"),
                    getattr(form, "refusal_reason", "unknown"))
        return render(request, self.template_name, {"form": form})


class UserLogoutView(View):
    """
    Logs out the user and redirects to home page with feedback.
    """

    def get(self, request):
        logout(request)
        messages.info(request, "You have been logged out successfully.")
        return redirect("core:home")

    def post(self, request):
        logout(request)
        messages.info(request, "You have been logged out successfully.")
        return redirect("core:home")


@login_required
def profile_view(request):
    """
    Allows user to view and update personal profile information.
    """
    if request.method == "POST":
        from apps.payments.services import lock_practice_user
        try:
            with transaction.atomic():
                # Starts and profile changes take the same lock before checking
                # the active attempts, so neither can race the other.
                user = lock_practice_user(request.user)
                original_email = user.email
                form = UserProfileForm(request.POST, request.FILES, instance=user)
                if form.is_valid():
                    user = form.save(commit=False)
                    from .verification import invalidate_changed_email
                    email_changed = invalidate_changed_email(user, original_email)
                    user.save()
                    form.save_m2m()
                    messages.success(request, "Your profile has been updated successfully.")
                    if email_changed:
                        # The new address must be verified; old signed links no
                        # longer match. Active tests remain accessible.
                        from .verification import send_verification, status_message
                        transaction.on_commit(lambda: status_message(request, send_verification(user)))
                        return redirect("accounts:verification_pending")
                    return redirect("accounts:profile")
        except User.DoesNotExist:
            raise Http404() from None
        except OperationalError as exc:
            if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
                raise
            response = HttpResponse("Your profile is busy. Please retry; any test timer continues.", status=503)
            response["Retry-After"] = "1"
            return response
    else:
        form = UserProfileForm(instance=request.user)

    return render(request, "accounts/profile.html", {"form": form, "user": request.user})


@login_required
def verification_pending(request):
    if request.user.is_verified or not request.user.verification_required:
        return redirect("core:dashboard_router")
    from apps.exams.models import ExamAttempt
    from django.conf import settings
    from django.utils import timezone
    active = ExamAttempt.objects.filter(student=request.user, status=ExamAttempt.AttemptStatus.IN_PROGRESS).select_related("exam")
    resend_wait = 0
    if request.user.verification_sent_at:
        elapsed = (timezone.now() - request.user.verification_sent_at).total_seconds()
        resend_wait = int(max(0, settings.EMAIL_VERIFICATION_RESEND_SECONDS - elapsed))
    from .verification import code_lifetime
    return render(request, "accounts/verification_pending.html", {
        "active_attempts": active,
        "resend_wait": resend_wait,
        "resend_window": settings.EMAIL_VERIFICATION_RESEND_SECONDS,
        "code_minutes": max(1, code_lifetime() // 60),
        "code_attempts": settings.EMAIL_VERIFICATION_CODE_ATTEMPTS,
    })


@login_required
def verification_resend(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    from .verification import send_verification, status_message
    from apps.core import throttle
    limits = dict(limit_name="THROTTLE_VERIFY_LIMIT", window_name="THROTTLE_VERIFY_WINDOW",
                  default_limit=6, default_window=900)
    if throttle.is_blocked("verify-resend", request, str(request.user.pk), **limits):
        wait = throttle.penalise("verify-resend", request, str(request.user.pk), **limits)
        minutes = max(1, round(wait / 60))
        messages.error(
            request,
            f"Too many verification emails were requested. Try again in about {minutes} minute(s).",
        )
        return redirect("accounts:verification_pending")
    throttle.record_failure("verify-resend", request, str(request.user.pk), **limits)
    status_message(request, send_verification(request.user))
    return redirect("accounts:verification_pending")


@login_required
@require_POST
def verification_code_view(request):
    """Redeem the six digits from the verification email.

    The link in the same email stays valid; this exists because a code is what
    survives a phone: mail apps strip links, students open the message on a
    different device, and a local link cannot be opened elsewhere at all.
    """
    from .verification import code_attempts_left, redeem_verification_code
    if request.user.is_verified or not request.user.verification_required:
        return redirect("core:dashboard_router")
    outcome = redeem_verification_code(request.user, request.POST.get("code", ""))
    if outcome in ("verified", "already"):
        messages.success(request, "Your email address is verified. You can sign in from any device and start work now.")
        return redirect("core:dashboard_router")
    if outcome == "busy":
        response = HttpResponse("Verification is busy. Please try again.", status=503)
        response["Retry-After"] = "1"
        return response
    if outcome == "format":
        messages.error(request, "Enter the six digits from the verification email.")
    elif outcome == "expired":
        messages.error(request, "That code has expired. Request a new email and use the newest code.")
    elif outcome == "locked":
        messages.error(request, "Too many wrong codes. Request a new email; the current code cannot be used again.")
    else:
        left = code_attempts_left(request.user)
        messages.error(request, "That code is not correct. "
                       + (f"{left} attempt{'s' if left != 1 else ''} left before a new email is needed."
                          if left else "Request a new email to try again."))
    return redirect("accounts:verification_pending")


def verify_email_view(request, token):
    from .verification import token_user
    from django.utils.cache import patch_cache_control
    user = token_user(token)
    if request.method == "GET":
        response = render(request, "accounts/verification_confirm.html", {"valid": bool(user), "token": token})
        patch_cache_control(response, private=True, no_store=True)
        # Do not disclose a signed link to third-party resources, while still
        # allowing the browser's same-origin CSRF-protected confirmation POST.
        # `no-referrer` can make browsers send Origin: null and break Django CSRF.
        response["Referrer-Policy"] = "same-origin"
        return response
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    if not user:
        messages.error(request, "This verification link is invalid, expired or has already been used. Request a new link.")
        return redirect("accounts:verification_pending" if request.user.is_authenticated else "accounts:login")
    import uuid
    from apps.payments.services import lock_practice_user
    try:
        with transaction.atomic():
            locked = lock_practice_user(user)
            # Check again after locking: a resend or email change invalidates this link.
            verified_user = token_user(token)
            if not verified_user:
                messages.error(request, "This verification link is no longer valid. Request a new link.")
            else:
                locked.is_verified = True
                locked.verification_token = uuid.uuid4()
                locked.save(update_fields=["is_verified", "verification_token"])
                messages.success(request, "Your email address is verified. You may sign in and start practising.")
    except User.DoesNotExist:
        messages.error(request, "This verification link is no longer valid.")
        return redirect("accounts:login")
    except OperationalError as exc:
        if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
            raise
        response = HttpResponse("Verification is busy. Please retry this link.", status=503)
        response["Retry-After"] = "1"
        return response
    if request.user.is_authenticated and request.user.pk == user.pk:
        return redirect("core:dashboard_router")
    return redirect("accounts:login")


# Password Reset Views with custom templates
class CustomPasswordResetView(PasswordResetView):
    form_class = PasswordResetRequestForm
    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/emails/password_reset_email.html"
    subject_template_name = "accounts/emails/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    def post(self, request, *args, **kwargs):
        from apps.core import throttle
        limits = dict(limit_name="THROTTLE_RESET_LIMIT", window_name="THROTTLE_RESET_WINDOW",
                      default_limit=5, default_window=3600)
        if throttle.is_blocked("password-reset", request, "", **limits):
            form = self.get_form()
            form.add_error(None, "Too many reset requests from here. Wait a while and try again.")
            response = self.render_to_response(self.get_context_data(form=form), status=429)
            response["Retry-After"] = str(
                throttle.penalise("password-reset", request, "", **limits)
                or limits["default_window"])
            return response
        throttle.record_failure("password-reset", request, "", **limits)
        return super().post(request, *args, **kwargs)


class CustomPasswordResetDoneView(PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class CustomPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")


class CustomPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"

