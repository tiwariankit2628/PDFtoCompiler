import hashlib
import logging
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordResetForm,
    SetPasswordForm,
    UserCreationForm,
)
from django.core.cache import cache

from apps.exams.models import Category
from apps.core.exam_targets import ExamTrack
from .models import User


logger = logging.getLogger(__name__)

STUDENT_TARGET_CHOICES = [("", "Select your exam"), ("JEE", "JEE (Main and Advanced)"), ("NEET", "NEET")]


def _configure_student_target(form):
    form.fields["target_exam"] = forms.ChoiceField(
        choices=STUDENT_TARGET_CHOICES, required=True, label="Target exam",
        help_text="JEE includes both Main and Advanced. You can change this after finishing active tests.",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    if form.instance.pk:
        form.initial["target_exam"] = (form.instance.exam_track or "").upper()


def _validate_track_change(form, target):
    if not form.instance.pk or not target or target.lower() == form.instance.exam_track:
        return target
    from django.db.models import Q
    from django.utils import timezone
    from apps.exams.models import ExamAttempt
    if ExamAttempt.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        student=form.instance, status=ExamAttempt.AttemptStatus.IN_PROGRESS,
    ).exists():
        raise forms.ValidationError("Finish your active test before changing your target exam. Your timer will continue normally.")
    return target


class BootstrapFormMixin:
    """Adds Bootstrap 5 classes to form widgets."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.update({"class": "form-check-input"})
            elif isinstance(field.widget, forms.FileInput):
                field.widget.attrs.update({"class": "form-control"})
            elif isinstance(field.widget, forms.SelectMultiple):
                field.widget.attrs.update({"class": "form-select", "size": "5"})
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.update({"class": "form-select"})
            else:
                existing_class = field.widget.attrs.get("class", "")
                field.widget.attrs["class"] = f"form-control {existing_class}".strip()


class PasswordResetRequestForm(BootstrapFormMixin, PasswordResetForm):
    """Reset mail that is branded, host-safe and rate limited.

    Django writes the reset link from the request's Host header. This form
    prefers the configured PUBLIC_BASE_URL instead, so a spoofed Host cannot
    redirect a reset link, and it stops the same inbox being mailed repeatedly.
    """

    RESET_COOLDOWN_SECONDS = 60
    RESET_DAILY_PER_ADDRESS = 5

    def _throttle_key(self, email, suffix):
        digest = hashlib.sha256((email or "").strip().lower().encode()).hexdigest()[:32]
        return f"password-reset:{suffix}:{digest}"

    def clean(self):
        data = super().clean()
        email = (data.get("email") or "").strip()
        if email:
            if cache.get(self._throttle_key(email, "cooldown")):
                self.add_error("email",
                    "A reset link was requested moments ago. Please wait a minute before trying again.")
            elif (cache.get(self._throttle_key(email, "daily"), 0) or 0) >= self.RESET_DAILY_PER_ADDRESS:
                self.add_error("email",
                    "Too many reset requests for this address today. Please contact support.")
        return data

    def get_users(self, email):
        """Send a reset link to Google-created accounts as well.

        Django skips every user whose password is unusable, which is exactly the
        state a "Continue with Google" sign-up leaves behind. Those people asked
        for a reset, were told a link was on its way, and never received one, so
        the only password they could try was one that did not exist yet. The
        confirm page sets a first password just as happily, so they can now move
        from Google-only to a password they choose.
        """
        email_field_name = User._meta.get_field("email").name
        return User.objects.filter(**{
            f"{email_field_name}__iexact": email,
            "is_active": True,
        })

    def save(self, *args, **kwargs):
        email = self.cleaned_data["email"]
        cache.set(self._throttle_key(email, "cooldown"), 1, self.RESET_COOLDOWN_SECONDS)
        key = self._throttle_key(email, "daily")
        try:
            cache.add(key, 0, 60 * 60 * 24)
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, 60 * 60 * 24)
        return super().save(*args, **kwargs)

    def send_mail(self, subject_template_name, email_template_name, context,
                  from_email, to_email, html_email_template_name=None):
        """Brand the message, then let the configured public origin win."""
        from .verification import daily_quota_remaining, record_sent_message
        remaining = daily_quota_remaining()
        if remaining is not None and remaining <= 0:
            logger.warning("Daily email budget is exhausted; a password reset mail was not sent.")
            return
        context = dict(context)
        context["platform_name"] = getattr(settings, "PLATFORM_NAME", "PARIKSHARA")
        context["support_email"] = getattr(settings, "PLATFORM_SUPPORT_EMAIL", "")
        # Assets referenced from an inbox need an absolute URL; the shared
        # helper falls back to the live domain when PUBLIC_BASE_URL is unset.
        from apps.core.emails import brand_context
        context.update(brand_context())
        base = (getattr(settings, "PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
        parts = urlsplit(base) if base else None
        if parts and parts.scheme in ("http", "https") and parts.hostname:
            context["protocol"] = parts.scheme
            context["domain"] = parts.netloc
        super().send_mail(subject_template_name, email_template_name, context,
                          from_email, to_email,
                          html_email_template_name or "accounts/emails/password_reset_email_html.html")
        if remaining is not None:
            record_sent_message()


class UserLoginForm(BootstrapFormMixin, AuthenticationForm):
    """
    Login form allowing authentication with either username or email.
    """

    username = forms.CharField(
        label="Username or Email",
        widget=forms.TextInput(
            attrs={"placeholder": "Enter username or email address", "autocomplete": "username"}
        ),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Enter your password", "autocomplete": "current-password"}),
    )

    # Filled in by ``_failure_message`` so the view can log why a sign-in was
    # refused without ever recording the password that was typed.
    refusal_reason = "unknown-account"

    # A wrong password and an account that cannot use a password at all used to
    # read the same, so a Google sign-up saw "invalid password" for a password
    # it never had. The account is only inspected after authentication failed,
    # and the hint never says whether the password was right.
    def clean(self):
        identity = (self.cleaned_data.get("username") or "").strip()
        password = self.cleaned_data.get("password")

        if identity and password:
            self.user_cache = self._authenticate(identity, password)
            if self.user_cache is None:
                raise forms.ValidationError(self._failure_message(identity))
            self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data

    def _authenticate(self, identity, password):
        """Sign in with the username or with any account on that email.

        ``User.email`` is unique in the database but not case-sensitively, so the
        same address can appear twice with different capitalisation. An exact
        ``get()`` raised there and turned a sign-in into a server error.
        """
        user = authenticate(self.request, username=identity, password=password)
        if user is not None:
            return user
        if "@" not in identity:
            return None
        for account in User.objects.filter(email__iexact=identity).order_by("pk")[:5]:
            user = authenticate(self.request, username=account.username, password=password)
            if user is not None:
                return user
        return None

    def _failure_message(self, identity):
        """The generic error, plus a reason when the account cannot take a password.

        The extra line never says whether the password was right: it only covers
        the states a password cannot fix (deactivated, or no password at all
        because the account signs in with Google). The reason is also kept on the
        form so the view can log it; the log never contains the password.
        """
        base = "Invalid username/email or password. Please verify your credentials."
        self.refusal_reason = "wrong-password"
        if "@" not in identity:
            self.refusal_reason = "unknown-account"
            return base
        account = User.objects.filter(email__iexact=identity).order_by("pk").first()
        if account is None:
            self.refusal_reason = "unknown-account"
            return base
        if not account.is_active:
            self.refusal_reason = "inactive"
            return f"{base} This account is deactivated; contact support to restore access."
        if not account.has_usable_password():
            self.refusal_reason = "no-password"
            return (f"{base} This account was created with Google and has no password yet: "
                    "use \u201cContinue with Google\u201d, or set one with \u201cForgot password?\u201d first.")
        return base


class StudentRegistrationForm(BootstrapFormMixin, forms.ModelForm):
    """
    Student registration with clean validation and password confirmation.
    """

    first_name = forms.CharField(
        label="First Name",
        max_length=50,
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "e.g. John"}),
    )
    last_name = forms.CharField(
        label="Last Name",
        max_length=50,
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Doe"}),
    )
    username = forms.CharField(
        label="Username",
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "Choose a unique username"}),
    )
    email = forms.EmailField(
        label="Email Address",
        required=True,
        widget=forms.EmailInput(attrs={"placeholder": "name@example.com"}),
    )
    target_exam = forms.ChoiceField(label="Target examination", choices=STUDENT_TARGET_CHOICES, required=True)
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}),
        min_length=8,
    )
    confirm_password = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Re-enter your password"}),
    )

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "username",
            "email",
            "target_exam",
            "password",
        ]

    existing_account = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, hint in {
            "first_name": "given-name", "last_name": "family-name", "username": "username",
            "email": "email", "password": "new-password", "confirm_password": "new-password",
        }.items():
            self.fields[name].widget.attrs["autocomplete"] = hint

    def clean_username(self):
        username = self.cleaned_data.get("username").strip().lower()
        clash = User.objects.filter(username__iexact=username).first()
        if clash:
            # Someone registering again with an email that is already on file
            # sees the email message below; a second "username taken" next to
            # it only buries the one error that tells them what to do.
            typed_email = (self.data.get("email") or "").strip().lower()
            same_person = bool(typed_email and clash.email and clash.email.strip().lower() == typed_email)
            if not same_person:
                raise forms.ValidationError(
                    "This username is already taken. Pick a short name that is not your email address.")
        return username

    def clean_email(self):
        """Never leave an existing account at a dead end.

        A returning visitor (or someone whose first attempt already created the
        account) used to get the flat line "An account with this email already
        exists" with no way forward, which reads like a bug: the account is real
        and sits in the admin, but the form looks broken. Each case now says
        what actually happened and what to click next.
        """
        email = self.cleaned_data.get("email").strip().lower()
        existing = User.objects.filter(email__iexact=email).order_by("-pk").first()
        self.existing_account = existing
        if existing:
            if not existing.has_usable_password():
                raise forms.ValidationError(
                    "This email already has an account created with Google. "
                    "Use “Continue with Google” above to sign in.")
            if not existing.is_verified:
                raise forms.ValidationError(
                    "This email already has an account that is not verified yet. "
                    "Sign in below to finish verifying it.")
            raise forms.ValidationError(
                "An account with this email already exists. Sign in below instead.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and confirm_password and password != confirm_password:
            self.add_error("confirm_password", "Passwords do not match.")

        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        user.role = User.Roles.STUDENT
        user.exam_track = self.cleaned_data["target_exam"].lower()
        if commit:
            user.save()
        return user


class PublicRegistrationForm(StudentRegistrationForm):
    """Public self-registration with a server-validated Student/Teacher choice.

    Only STUDENT and TEACHER can ever be created here — admin, staff, superuser,
    and category assignment are never settable from public registration. A missing
    role defaults to STUDENT so older clients that post the legacy form keep
    working unchanged.
    """

    # Only these two roles may be self-selected. Anything else is rejected.
    PUBLIC_ROLES = {User.Roles.STUDENT, User.Roles.TEACHER}

    role = forms.ChoiceField(
        label="I am registering as",
        choices=[
            (User.Roles.STUDENT, "Student"),
            (User.Roles.TEACHER, "Teacher"),
        ],
        required=False,  # legacy clients may omit it
        initial=User.Roles.STUDENT,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Teachers may register without a track; students must choose one even
        # if a legacy client omits the role field (which defaults to STUDENT).
        self.fields["target_exam"].required = False

    def clean_role(self):
        role = (self.cleaned_data.get("role") or User.Roles.STUDENT)
        if role not in self.PUBLIC_ROLES:
            raise forms.ValidationError("Choose either Student or Teacher.")
        return role

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get("role") or User.Roles.STUDENT) == User.Roles.STUDENT and not cleaned.get("target_exam"):
            self.add_error("target_exam", "Students must choose JEE or NEET.")
        return cleaned

    def save(self, commit=True):
        # Build the user without committing, then apply only the vetted role.
        user = super().save(commit=False)
        role = self.cleaned_data.get("role") or User.Roles.STUDENT
        if role not in self.PUBLIC_ROLES:
            role = User.Roles.STUDENT
        user.role = role
        if role != User.Roles.STUDENT:
            user.exam_track = ""
        # Hard guarantees: public registration never grants elevated access.
        user.is_staff = False
        user.is_superuser = False
        if commit:
            user.save()
        return user


class GoogleSignupForm(BootstrapFormMixin, forms.Form):
    """Collect only local onboarding choices after Google has authenticated."""
    first_name = forms.CharField(label="First name", max_length=150)
    last_name = forms.CharField(label="Last name", max_length=150, required=False)
    role = forms.ChoiceField(label="I am joining as", choices=[
        (User.Roles.STUDENT, "Student"), (User.Roles.TEACHER, "Teacher"),
    ], initial=User.Roles.STUDENT)
    target_exam = forms.ChoiceField(label="Target examination", choices=STUDENT_TARGET_CHOICES, required=False)

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        if role == User.Roles.STUDENT and not cleaned.get("target_exam"):
            self.add_error("target_exam", "Students must choose JEE or NEET.")
        if role == User.Roles.TEACHER:
            cleaned["target_exam"] = ""
        return cleaned


class GoogleSetPasswordForm(BootstrapFormMixin, SetPasswordForm):
    """Optional password for an authenticated Google-only account."""


class UserProfileForm(BootstrapFormMixin, forms.ModelForm):
    """Student targets are explicit; teachers keep their existing profile text."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # target_exam predates structured tracks and may contain valuable free
        # text.  The selection field is only a UI adapter for exam_track.
        self.original_target_exam = self.instance.target_exam
        if self.instance.is_student:
            _configure_student_target(self)

    def clean_target_exam(self):
        value = self.cleaned_data.get("target_exam", "")
        return _validate_track_change(self, value) if self.instance.is_student else value

    def save(self, commit=True):
        user = super().save(commit=False)
        if user.is_student:
            user.target_exam = self.original_target_exam
            user.exam_track = self.cleaned_data["target_exam"].lower()
        if commit:
            user.save()
            self.save_m2m()
        return user

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "institute_name",
            "target_exam",
            "bio",
            "avatar",
        ]
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 3, "placeholder": "Brief bio or notes..."}),
        }

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if (
            User.objects.filter(email__iexact=email)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError("An account with this email already exists.")
        return email


# ==============================================================================
# ADMINISTRATIVE MANAGEMENT FORMS (STUDENTS, TEACHERS, ADMINS)
# ==============================================================================

class StudentAdminCreateForm(BootstrapFormMixin, forms.ModelForm):
    """Admin form to create a new student candidate."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_student_target(self)

    password = forms.CharField(
        label="Initial Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}),
        min_length=8,
    )

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "username",
            "email",
            "password",
            "phone",
            "target_exam",
            "institute_name",
            "is_active",
            "is_verified",
        ]

    def clean_username(self):
        username = self.cleaned_data.get("username").strip().lower()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Username is already taken.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email is already registered.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        user.role = User.Roles.STUDENT
        user.exam_track = self.cleaned_data["target_exam"].lower()
        if commit:
            user.save()
        return user


class StudentAdminUpdateForm(BootstrapFormMixin, forms.ModelForm):
    """Admin form to edit existing student candidate."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original_target_exam = self.instance.target_exam
        self.original_email = self.instance.email
        _configure_student_target(self)

    def clean_target_exam(self):
        return _validate_track_change(self, self.cleaned_data.get("target_exam", ""))

    def save(self, commit=True):
        user = super().save(commit=False)
        user.target_exam = self.original_target_exam
        user.exam_track = self.cleaned_data["target_exam"].lower()
        if commit:
            user.save()
            self.save_m2m()
        return user

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "target_exam",
            "institute_name",
            "bio",
            "is_active",
            "is_verified",
            "free_test_attempted",
        ]

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Email is already used by another account.")
        return email


class TeacherAdminCreateForm(BootstrapFormMixin, forms.ModelForm):
    """Admin form to create a new Teacher / Content Manager."""

    password = forms.CharField(
        label="Initial Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}),
        min_length=8,
    )
    assigned_categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.all(),
        required=False,
        label="Permitted Examination Categories",
        help_text="Select categories this teacher is authorized to author and manage.",
    )

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "username",
            "email",
            "password",
            "phone",
            "institute_name",
            "assigned_categories",
            "is_active",
        ]

    def clean_username(self):
        username = self.cleaned_data.get("username").strip().lower()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Username is already taken.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email is already registered.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        user.role = User.Roles.TEACHER
        user.is_staff = True
        user.is_verified = True
        if commit:
            user.save()
            self.save_m2m()
        return user


class TeacherAdminUpdateForm(BootstrapFormMixin, forms.ModelForm):
    """Admin form to edit existing Teacher / Content Manager."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original_email = self.instance.email

    assigned_categories = forms.ModelMultipleChoiceField(
        queryset=Category.objects.all(),
        required=False,
        label="Permitted Examination Categories",
        help_text="Select categories this teacher is authorized to author and manage.",
    )

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "institute_name",
            "bio",
            "assigned_categories",
            "is_active",
        ]

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Email is already used by another account.")
        return email


class AdminUserCreateForm(BootstrapFormMixin, forms.ModelForm):
    """Super Admin form to create a new Administrator."""

    password = forms.CharField(
        label="Initial Password",
        widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}),
        min_length=8,
    )

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "username",
            "email",
            "password",
            "phone",
            "is_active",
        ]

    def clean_username(self):
        username = self.cleaned_data.get("username").strip().lower()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Username is already taken.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email is already registered.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        user.role = User.Roles.ADMIN
        user.is_staff = True
        user.is_verified = True
        if commit:
            user.save()
        return user


class AdminUserUpdateForm(BootstrapFormMixin, forms.ModelForm):
    """Super Admin form to edit an existing Administrator."""

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "is_active",
        ]

    def clean_email(self):
        email = self.cleaned_data.get("email").strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Email is already used by another account.")
        return email
