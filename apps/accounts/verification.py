"""Time-limited, email-bound verification without trusting a request Host."""
import hashlib
import hmac
import logging
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.core.mail import send_mail as _django_send_mail
from django.db import OperationalError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from .models import User

logger = logging.getLogger(__name__)
SALT = "accounts.email-verification.v1"
CODE_LENGTH = 6


def _verification_html(*, code, minutes, url):
    """The branded body, or None when rendering fails.

    A broken template must never block an account confirmation, so the caller
    falls back to the plain-text mail it has always sent.
    """
    try:
        from apps.core.emails import render_html
        return render_html("emails/verification_code.html", code=code, minutes=minutes, url=url)
    except Exception:
        logger.exception("Verification email HTML could not be rendered; sending text only")
        return None


def send_mail(subject, message, from_email, recipient_list, fail_silently=False,
              html_message=None):
    """Plain text always; branded HTML when a template rendered one.

    The HTML part is only an alternative: a client that cannot render it, a
    watch, or a plain-text-only reader still shows the full message and the
    verification link.
    """
    if not html_message:
        return _django_send_mail(subject, message, from_email, recipient_list,
                                 fail_silently=fail_silently)
    email = EmailMultiAlternatives(subject, message, from_email, recipient_list)
    email.attach_alternative(html_message, "text/html")
    return email.send(fail_silently=fail_silently)


def invalidate_changed_email(user, original_email):
    """A verified address cannot transfer its verification to a new address."""
    if (original_email or "").casefold() == (user.email or "").casefold():
        return False
    user.is_verified = False
    user.verification_required = True
    user.verification_token = uuid.uuid4()
    user.verification_sent_at = None
    return True


def base_url():
    value = settings.PUBLIC_BASE_URL
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
                or parts.path not in ("", "/") or parts.query or parts.fragment
                or (not settings.DEBUG and parts.scheme != "https")):
            return ""
        # Invalid port raises ValueError. A configured base URL, not the Host
        # header, determines the destination in every verification email.
        parts.port
        return value.rstrip("/")
    except ValueError:
        return ""


def daily_quota_key():
    return "verification-email-count:" + timezone.now().date().isoformat()


def daily_quota_remaining():
    """How many messages the configured provider budget still allows today."""
    limit = int(getattr(settings, "EMAIL_DAILY_LIMIT", 0) or 0)
    if limit <= 0:
        return None
    used = cache.get(daily_quota_key(), 0) or 0
    return max(0, limit - used)


def record_sent_message():
    limit = int(getattr(settings, "EMAIL_DAILY_LIMIT", 0) or 0)
    if limit <= 0:
        return
    key = daily_quota_key()
    try:
        cache.add(key, 0, 60 * 60 * 26)
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, 60 * 60 * 26)


def code_lifetime():
    return int(getattr(settings, "EMAIL_VERIFICATION_CODE_MAX_AGE", 900) or 900)


def verification_code(user):
    """The six digits that travel in the same email as the link.

    Derived from the account, its current address and the current token, so a
    resend rotates the token and the code together: the previous code dies at
    the same moment the previous link does, and nothing extra is stored.
    """
    seed = f"{user.pk}:{(user.email or '').casefold()}:{user.verification_token}"
    digest = hmac.new(str(settings.SECRET_KEY).encode("utf-8"), seed.encode("utf-8"), hashlib.sha256).digest()
    return str(int.from_bytes(digest[:8], "big") % (10 ** CODE_LENGTH)).zfill(CODE_LENGTH)


def normalise_code(value):
    """A student may type "482 913" or paste "482-913"; only the digits matter."""
    digits = "".join(character for character in str(value or "") if character.isdigit())
    return digits if len(digits) == CODE_LENGTH else ""


def code_is_current(user):
    sent = getattr(user, "verification_sent_at", None)
    if not sent:
        return False
    return timezone.now() - sent <= timedelta(seconds=code_lifetime())


def _attempt_key(user):
    return f"verification-code-attempts:{user.pk}:{user.verification_token}"


def code_attempts_allowed():
    return int(getattr(settings, "EMAIL_VERIFICATION_CODE_ATTEMPTS", 5) or 5)


def code_attempts_left(user):
    used = cache.get(_attempt_key(user), 0) or 0
    return max(0, code_attempts_allowed() - int(used))


def record_code_failure(user):
    key = _attempt_key(user)
    lifetime = code_lifetime() + 60
    try:
        cache.add(key, 0, lifetime)
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, lifetime)


def redeem_verification_code(user, code):
    """Redeem a typed code under the same row lock as the email link.

    Returns "verified", "already", "expired", "locked", "invalid", "format" or
    "busy". A wrong code counts against a small budget tied to the current
    token, so guessing six digits is not viable and a resend clears the budget.
    """
    entered = normalise_code(code)
    if not entered:
        return "format"
    if user.is_verified or not user.verification_required:
        return "already"
    from apps.payments.services import lock_practice_user
    try:
        with transaction.atomic():
            locked = lock_practice_user(user)
            if not locked.is_active:
                return "invalid"
            if locked.is_verified or not locked.verification_required:
                return "already"
            if not code_is_current(locked):
                return "expired"
            if code_attempts_left(locked) <= 0:
                return "locked"
            if not hmac.compare_digest(verification_code(locked), entered):
                record_code_failure(locked)
                return "invalid"
            locked.is_verified = True
            locked.verification_token = uuid.uuid4()
            locked.save(update_fields=["is_verified", "verification_token"])
    except User.DoesNotExist:
        return "invalid"
    except OperationalError as exc:
        if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
            raise
        return "busy"
    return "verified"


def send_verification(user):
    base = base_url()
    if not base:
        # A student cannot act on this one, but the operator can: the address the
        # site is published under is missing or malformed (PUBLIC_BASE_URL).
        logger.warning("Verification email skipped: PUBLIC_BASE_URL is missing or invalid.")
        return "no_origin"
    from apps.payments.services import lock_practice_user
    try:
        with transaction.atomic():
            # Serialize with profile/admin edits and confirmation on SQLite as
            # well as PostgreSQL; never issue a link using a stale address.
            locked = lock_practice_user(user)
            if not locked.is_active:
                return "inactive"
            if locked.is_verified:
                return "verified"
            if locked.verification_sent_at and (timezone.now() - locked.verification_sent_at).total_seconds() < settings.EMAIL_VERIFICATION_RESEND_SECONDS:
                return "throttled"
            locked.verification_token = uuid.uuid4()
            locked.verification_sent_at = timezone.now()
            locked.save(update_fields=["verification_token", "verification_sent_at"])
            token = signing.dumps({"uid": locked.pk, "email": locked.email, "nonce": str(locked.verification_token)}, salt=SALT, compress=True)
            address = locked.email
    except User.DoesNotExist:
        return "inactive"
    except OperationalError as exc:
        if connection.vendor != "sqlite" or "locked" not in str(exc).lower():
            raise
        return "busy"
    url = base + reverse("accounts:verify_email", kwargs={"token": token})
    remaining = daily_quota_remaining()
    if remaining is not None and remaining <= 0:
        logger.warning("Daily email budget is exhausted; the verification email was not sent.")
        return "quota"
    code = verification_code(locked)
    minutes = max(1, code_lifetime() // 60)
    try:
        count = send_mail(
            f"{code} is your {settings.PLATFORM_NAME} verification code",
            f"Your {settings.PLATFORM_NAME} verification code is {code}\n\n"
            f"Enter it on the verification page. It expires in {minutes} minutes.\n\n"
            f"Or open this link instead:\n{url}\n\n"
            "The link expires after 24 hours. If you did not create this account, ignore this email.",
            settings.DEFAULT_FROM_EMAIL, [address], fail_silently=False,
            html_message=_verification_html(code=code, minutes=minutes, url=url),
        )
        if count != 1:
            return "send_failed"
        record_sent_message()
    except Exception as exc:
        # The class name is enough for the operator (SMTPAuthenticationError,
        # ConnectionRefusedError, ...); the message can contain hostnames and is
        # never logged, and the URL/token/password never leave the process.
        logger.warning("Verification email could not be submitted to the configured "
                       "backend (%s).", type(exc).__name__)
        return "send_failed"
    if settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend":
        return "console"
    return "sent"


def notify_admin_of_verification(request, user):
    """Never expose the verification URL or imply that mail was delivered."""
    from django.contrib import messages
    outcome = send_verification(user)
    if outcome == "sent":
        messages.info(request, "A verification email was submitted for the updated account.")
    elif outcome == "console":
        messages.warning(request, "The updated account's verification link was printed to the development console, not delivered.")
    elif outcome != "verified":
        messages.warning(request, "The updated address needs verification, but the email was not sent. The account can request another link.")


def token_user(token):
    if len(token) > 4096:
        return None
    try:
        data = signing.loads(token, salt=SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
        if not isinstance(data, dict) or not isinstance(data.get("uid"), int):
            return None
        user = User.objects.filter(pk=data["uid"], is_active=True).first()
        if (not user or user.is_verified or user.email != data.get("email")
                or str(user.verification_token) != data.get("nonce")):
            return None
        return user
    except (signing.BadSignature, TypeError, ValueError):
        return None


def status_message(request, status):
    from django.contrib import messages
    if status == "sent":
        messages.info(request, "A verification email was submitted to the mail service. Enter the six-digit code from it, or open the link in it. Check your inbox and spam folder.")
    elif status == "console":
        messages.warning(request, "Development mode: the verification code and link were printed to the server console, not delivered by email.")
    elif status == "throttled":
        user = getattr(request, "user", None)
        wait = 0
        if user is not None and getattr(user, "verification_sent_at", None):
            elapsed = (timezone.now() - user.verification_sent_at).total_seconds()
            wait = int(max(0, settings.EMAIL_VERIFICATION_RESEND_SECONDS - elapsed))
        if wait > 0:
            messages.warning(request, f"A code and link were sent {int(max(0, settings.EMAIL_VERIFICATION_RESEND_SECONDS - wait))} seconds ago. You can request another one in {wait} seconds.")
        else:
            messages.warning(request, "A verification email was requested moments ago. Please wait before requesting another one.")
    elif status == "quota":
        messages.error(request, "The daily verification email limit has been reached. Please contact support and try again tomorrow.")
    elif status == "no_origin":
        # This is a server configuration gap, not something the student did.
        messages.error(
            request,
            "This site's public address is not configured yet, so the verification "
            "link cannot be created. The account exists — please tell the site owner "
            "to set PUBLIC_BASE_URL, then request the email again.")
    elif status == "send_failed":
        messages.error(
            request,
            "The mail service did not accept the verification email. Try again in a "
            "minute; if it keeps failing, contact support — the account itself is fine.")
    elif status == "busy":
        messages.warning(
            request,
            "The site was busy while sending the email. Nothing was lost — request it again.")
    elif status in ("inactive", "unavailable"):
        messages.error(
            request,
            "This account cannot receive a verification email right now. Please contact support.")
