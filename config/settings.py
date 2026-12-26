"""
Django settings for CBT Examination Platform.
Configured for commercial-grade scalability, security, and modularity.
"""

import datetime
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file
load_dotenv(BASE_DIR / ".env")

# ------------------------------------------------------------------------------
# CORE SECURITY & ENVIRONMENT
# ------------------------------------------------------------------------------
SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "django-insecure-cbt-default-dev-key-change-in-production-random-hash-98213"
)

DEBUG = os.environ.get("DEBUG", "True").lower() in ("true", "1", "yes")

# A production/staging deployment keeps DENY. A local preview inside an iframe
# can override it; an empty value removes the header entirely.
X_FRAME_OPTIONS = os.environ.get("X_FRAME_OPTIONS", "DENY")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0").split(",")
    if host.strip()
]
if DEBUG:
    for dev_host in ["testserver", "localhost", "127.0.0.1", "[::1]"]:
        if dev_host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(dev_host)

# Configure trusted origins explicitly when behind a preview/reverse proxy.
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if origin.strip()]
# A reverse proxy that terminates TLS must tell Django the request was https,
# otherwise every generated link and cookie decision is wrong.
TRUST_PROXY_HTTPS = os.environ.get("TRUST_PROXY_HTTPS", "False").lower() in ("true", "1", "yes")
if TRUST_PROXY_HTTPS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# ------------------------------------------------------------------------------
# PLATFORM BRANDING & CONFIGURATION
# ------------------------------------------------------------------------------
PLATFORM_NAME = os.environ.get("PLATFORM_NAME", "PARIKSHARA")

# ------------------------------------------------------------------------------
# PUBLIC IDENTITY / SEO
# ------------------------------------------------------------------------------
# The public origin for canonical links, the sitemap and structured data is
# PUBLIC_BASE_URL when it is set (see the email section below); otherwise it is
# this host, so www and non-www never compete as two copies of the same site.
# Requests arriving on another host (www.parikshara.in, an old IP, the raw
# hostname) get a 301 to this host instead of being indexed twice.
CANONICAL_HOST = os.environ.get("CANONICAL_HOST", "parikshara.in").strip().lower()

# Search-engine and analytics identifiers. Empty means "emit nothing", so a
# development copy never reports into the live property.
GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
BING_SITE_VERIFICATION = os.environ.get("BING_SITE_VERIFICATION", "").strip()
GA4_MEASUREMENT_ID = os.environ.get("GA4_MEASUREMENT_ID", "").strip()
# Analytics waits for a yes under India's DPDP Act; set this to False only if
# you have another consent mechanism in front of it.
GA4_CONSENT_REQUIRED = os.environ.get("GA4_CONSENT_REQUIRED", "True").lower() in ("true", "1", "yes")
if "testforge" in PLATFORM_NAME.lower():
    # The pre-rebrand value can survive in a local .env copy. The product is
    # PARIKSHARA now, so the old label is ignored instead of shipping again.
    PLATFORM_NAME = "PARIKSHARA"
PLATFORM_TAGLINE = os.environ.get("PLATFORM_TAGLINE", "Mock tests for JEE & NEET")
PLATFORM_SUPPORT_EMAIL = os.environ.get(
    "PLATFORM_SUPPORT_EMAIL", "pariksharasupport@gmail.com")
if "testforge" in PLATFORM_SUPPORT_EMAIL.lower() or "testforge" in PLATFORM_NAME.lower():
    PLATFORM_SUPPORT_EMAIL = "pariksharasupport@gmail.com"

# ------------------------------------------------------------------------------
# LEGAL / POLICY FACTS
# ------------------------------------------------------------------------------
# The terms, privacy and refund pages must say who is actually selling. Those
# facts come from the environment (POLICY_*) so an address or a GSTIN can be
# corrected on the server without editing code. Defaults describe the current
# business and stay deliberately conservative otherwise.
POLICY_ENTITY_NAME = os.environ.get("POLICY_ENTITY_NAME", PLATFORM_NAME.title())
POLICY_OWNER_NAME = os.environ.get("POLICY_OWNER_NAME", "Ankit Tiwari")
POLICY_ADDRESS = os.environ.get("POLICY_ADDRESS", "Bihar, India")
POLICY_JURISDICTION = os.environ.get("POLICY_JURISDICTION", "Patna, Bihar")
POLICY_PHONE = os.environ.get("POLICY_PHONE", "").strip()
POLICY_GSTIN = os.environ.get("POLICY_GSTIN", "").strip()
POLICY_EFFECTIVE_DATE = os.environ.get(
    "POLICY_EFFECTIVE_DATE", datetime.date.today().isoformat())
try:
    POLICY_REFUND_WINDOW_DAYS = max(1, int(os.environ.get("POLICY_REFUND_WINDOW_DAYS", "7")))
except ValueError:
    POLICY_REFUND_WINDOW_DAYS = 7

# ------------------------------------------------------------------------------
# APPLICATION DEFINITION
# ------------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

THIRD_PARTY_APPS = [
    # Any third-party Django packages
]

LOCAL_APPS = [
    "apps.core.apps.CoreConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.exams.apps.ExamsConfig",
    "apps.questions.apps.QuestionsConfig",
    "apps.payments.apps.PaymentsConfig",
    "apps.library.apps.LibraryConfig",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Before anything else: move www/old hosts to the canonical origin so a
    # crawler never sees the same page twice.
    "apps.core.seo.CanonicalHostMiddleware",
    "apps.core.security_headers.SecurityHeadersMiddleware",
    "apps.core.founder_security.FounderHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.middleware.EmailVerificationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.platform_context",
                "apps.core.context_processors.seo_context",
                "apps.accounts.context_processors.google_sign_in_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ------------------------------------------------------------------------------
# DATABASE CONFIGURATION
# ------------------------------------------------------------------------------
# Safe dual-mode database engine:
# - SQLite for seamless zero-setup local dev and automated test suites
# - PostgreSQL via psycopg (v3) for production or when DB_ENGINE=postgres
DB_ENGINE_CHOICE = os.environ.get("DB_ENGINE", "sqlite").lower()

if DB_ENGINE_CHOICE in ("postgres", "postgresql"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("DB_NAME", "testgen_cbt"),
            "USER": os.environ.get("DB_USER", "postgres"),
            "PASSWORD": os.environ.get("DB_PASSWORD", "postgres"),
            "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("DB_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# ------------------------------------------------------------------------------
# CUSTOM USER MODEL & AUTHENTICATION
# ------------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

# Argon2id first (memory-hard, no GPU shortcut); PBKDF2 stays listed so
# existing hashes keep verifying and Django re-hashes them on next login.
# Argon2id is the target hasher, but a missing argon2-cffi must never take the
# sign-in and sign-up pages down: a list that names an uninstallable hasher makes
# Django raise ValueError on the first password read or write. See
# apps/core/password_policy.py for the rule and deployment_check for the gate.
try:
    import argon2  # noqa: F401
except ImportError:  # pragma: no cover - exercised on a machine without argon2-cffi
    ARGON2_AVAILABLE = False
else:
    ARGON2_AVAILABLE = True

from apps.core.password_policy import password_hashers  # noqa: E402  (needs ARGON2_AVAILABLE)

PASSWORD_HASHERS = password_hashers(ARGON2_AVAILABLE)

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:dashboard_router"
LOGOUT_REDIRECT_URL = "core:home"

# ------------------------------------------------------------------------------
# INTERNATIONALIZATION & TIME
# ------------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# ------------------------------------------------------------------------------
# STATIC & MEDIA FILES
# ------------------------------------------------------------------------------
STATIC_URL = "/static/"
# Django's development staticfiles handler uses these finders; WhiteNoise serves
# the collected manifest from STATIC_ROOT in production.
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Student PDFs and crops are never exposed through MEDIA_URL. Keep this folder
# private in your web server and back it up as sensitive user data.
PRIVATE_PRACTICE_ROOT = os.environ.get("PRIVATE_PRACTICE_ROOT", str(BASE_DIR / "private_practice"))
PRACTICE_MIN_DURATION_MINUTES = int(os.environ.get("PRACTICE_MIN_DURATION_MINUTES", "5"))
PRACTICE_MAX_DURATION_MINUTES = int(os.environ.get("PRACTICE_MAX_DURATION_MINUTES", "360"))
PRACTICE_MAX_PDF_PAGES = int(os.environ.get("PRACTICE_MAX_PDF_PAGES", "100"))

# Page-wise study library: how many pages of every chapter stay free, and the
# resolution used when a chapter PDF is rendered into private page images.
LIBRARY_FREE_PAGES = int(os.environ.get("LIBRARY_FREE_PAGES", "3"))
LIBRARY_PAGE_DPI = int(os.environ.get("LIBRARY_PAGE_DPI", "140"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ------------------------------------------------------------------------------
# CELERY & REDIS
# ------------------------------------------------------------------------------
CELERY_ALWAYS_EAGER = os.environ.get("CELERY_ALWAYS_EAGER", "True").lower() in ("true", "1")
# Celery's namespaced setting is TASK_ALWAYS_EAGER, not ALWAYS_EAGER.
CELERY_TASK_ALWAYS_EAGER = CELERY_ALWAYS_EAGER
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/0")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
# Requires a running Celery worker AND beat; web requests also enforce expiry.
CELERY_BEAT_SCHEDULE = {
    "expire-private-practice-attempts": {
        "task": "apps.exams.tasks.expire_private_practice_attempts",
        "schedule": 30.0,
    },
    "expire-classroom-attempts": {
        "task": "apps.exams.tasks.expire_classroom_attempts",
        "schedule": 30.0,
    },
    "expire-series-attempts": {
        "task": "apps.exams.tasks.expire_series_attempts",
        "schedule": 30.0,
    },
}

# ------------------------------------------------------------------------------
# OCR & PDF PROCESSING
# ------------------------------------------------------------------------------
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "")

# Optional local MinerU backend (best local math/figure/table extraction).
# MINERU_PYTHON must point at the Python interpreter of a SEPARATE virtualenv
# with `mineru[torch]` installed; it is run as a subprocess so MinerU's heavy
# dependencies never enter this app's environment. Empty => the MinerU mode is
# unavailable. Parsing is fully local; no document is sent to any service.
MINERU_PYTHON = os.environ.get("MINERU_PYTHON", "")
MINERU_EFFORT = os.environ.get("MINERU_EFFORT", "medium")  # flash|medium (torch pipeline)
MINERU_MODEL_SOURCE = os.environ.get("MINERU_MODEL_SOURCE", "huggingface")
MINERU_MAX_PAGES = int(os.environ.get("MINERU_MAX_PAGES", "60"))
MINERU_TIMEOUT_SECONDS = int(os.environ.get("MINERU_TIMEOUT_SECONDS", "7200"))

# Optional, explicitly requested AI comparisons for completed private tests.
# The server must be a local-only Ollama instance; no model is bundled.
LOCAL_PRACTICE_AI_ENABLED = os.environ.get("LOCAL_PRACTICE_AI_ENABLED", "False").lower() in ("true", "1")
LOCAL_PRACTICE_AI_MODEL = os.environ.get("LOCAL_PRACTICE_AI_MODEL", "").strip()
# Optional local vision-capable model (e.g. an Ollama multimodal model) used only
# to compare image/image-first questions after submission. Empty = unavailable;
# no model is bundled or downloaded, and images are sent only to local Ollama.
LOCAL_PRACTICE_AI_VISION_MODEL = os.environ.get("LOCAL_PRACTICE_AI_VISION_MODEL", "").strip()
LOCAL_PRACTICE_AI_VISION_MAX_IMAGES = int(os.environ.get("LOCAL_PRACTICE_AI_VISION_MAX_IMAGES", "4"))
LOCAL_PRACTICE_AI_PORT = os.environ.get("LOCAL_PRACTICE_AI_PORT", "11434")
LOCAL_PRACTICE_AI_TIMEOUT = os.environ.get("LOCAL_PRACTICE_AI_TIMEOUT", "120")
LOCAL_PRACTICE_AI_MAX_QUESTIONS = os.environ.get("LOCAL_PRACTICE_AI_MAX_QUESTIONS", "300")

# ------------------------------------------------------------------------------
# RAZORPAY CONFIGURATION
# ------------------------------------------------------------------------------
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
# Colour of the pay button inside Razorpay's checkout window; the brand name
# and logo we pass there come from PLATFORM_NAME and static/brand/.
RAZORPAY_THEME_COLOR = os.environ.get("RAZORPAY_THEME_COLOR", "#101528").strip()
# "test" (default) accepts only rzp_test_ keys and needs sandbox credits on;
# "live" accepts only rzp_live_ keys and refuses sandbox credits outright, so a
# real customer can never be handed a test entitlement. Anything else falls back
# to test, which is the safe direction: a typo closes checkout, never opens it.
PAYMENTS_MODE = (os.environ.get("PAYMENTS_MODE", "test").strip().lower() or "test")
if PAYMENTS_MODE not in ("test", "live"):
    PAYMENTS_MODE = "test"
# Test payments are meaningful only in a disposable development/staging DB.
# Never enable this flag against production data or treat test funds as real.
ALLOW_TEST_PAYMENT_CREDITS = os.environ.get("ALLOW_TEST_PAYMENT_CREDITS", "False").lower() in ("true", "1", "yes")
LEGACY_BILLING_NEW_CHECKOUTS = False  # old subscriptions remain verifiable/cancellable

# ------------------------------------------------------------------------------
# EMAIL CONFIGURATION
# ------------------------------------------------------------------------------
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend"
)
# Gmail and most providers reject a From address that differs from the login,
# so the default sender is the support inbox itself.
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", f"{PLATFORM_NAME} <{PLATFORM_SUPPORT_EMAIL}>")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True").lower() in ("true", "1", "yes")
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "False").lower() in ("true", "1", "yes")
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "15"))
# Never build verification links from an untrusted request Host header.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
if not PUBLIC_BASE_URL and DEBUG:
    # Local development convenience: a constant loopback origin, never the Host
    # header, so verification links work on a fresh clone without an .env entry.
    # DEBUG=False has no such default -- a live site must state its own origin.
    PUBLIC_BASE_URL = "http://127.0.0.1:8000"
EMAIL_VERIFICATION_MAX_AGE = 24 * 60 * 60
# Password reset links are single use and expire sooner than Django's 3-day default.
PASSWORD_RESET_TIMEOUT = int(os.environ.get("PASSWORD_RESET_TIMEOUT", str(24 * 60 * 60)))
# Gmail allows roughly 500 recipients per rolling day on a free account (about
# 100 per message through SMTP). A local counter stops the app from burning the
# provider quota and silently blocking every later registration. 0 disables it.
EMAIL_DAILY_LIMIT = int(os.environ.get("EMAIL_DAILY_LIMIT", "0") or 0)
EMAIL_VERIFICATION_RESEND_SECONDS = int(os.environ.get("EMAIL_VERIFICATION_RESEND_SECONDS", "60"))
# The same email carries a six-digit code next to the link, because a link is a
# single point of failure on a phone: mail apps strip or mask it, the student
# opens the mail on a different device, or the link points at a local origin.
# A typed code survives all of that, so it is short-lived and attempt-limited.
EMAIL_VERIFICATION_CODE_MAX_AGE = int(os.environ.get("EMAIL_VERIFICATION_CODE_MAX_AGE", str(15 * 60)))
EMAIL_VERIFICATION_CODE_ATTEMPTS = int(os.environ.get("EMAIL_VERIFICATION_CODE_ATTEMPTS", "5"))

# Google Sign-In is separate from Gmail sending. Enable only after creating a
# Google OAuth web client and privately configuring its credentials and the
# exact PUBLIC_BASE_URL. A disabled/incomplete configuration never authenticates.
GOOGLE_SIGN_IN_ENABLED = os.environ.get("GOOGLE_SIGN_IN_ENABLED", "False").lower() in ("true", "1", "yes")
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()

# Independent Fernet key, not Django's SECRET_KEY. Empty/invalid means the
# founder area is unavailable; there is deliberately no default or auto-grant.
# Keep a different value in every environment and back it up securely.
FOUNDER_TOTP_ENCRYPTION_KEY = os.environ.get("FOUNDER_TOTP_ENCRYPTION_KEY", "").strip()

# ------------------------------------------------------------------------------
# SECURITY ENHANCEMENTS
# ------------------------------------------------------------------------------
# Razorpay's card and bank pages run in a popup that talks back to the checkout
# window. Django sends Cross-Origin-Opener-Policy: same-origin by default, which
# severs window.opener and leaves that popup stuck on about:blank. Keep the header
# in production (no popup is opened there) and drop it on a local sandbox so a
# test payment can actually finish.
if DEBUG:
    SECURE_CROSS_ORIGIN_OPENER_POLICY = None

# Content-Security-Policy and Permissions-Policy are added by
# apps.core.security_headers. The policy allows this origin plus Razorpay's
# hosted checkout only; set SECURITY_CSP_ENABLED=False to switch it off, or
# SECURITY_CSP_EXTRA to append one directive for a new integration.
SECURITY_CSP_ENABLED = os.environ.get("SECURITY_CSP_ENABLED", "True").lower() in ("true", "1", "yes")
SECURITY_CSP_EXTRA = os.environ.get("SECURITY_CSP_EXTRA", "").strip()

# Brute-force and abuse limits for public entry points (apps.core.throttle).
# The counter lives in the cache, so run one shared cache in production.
# A test run signs in and registers many times from one address on purpose, so
# the suite gets a high ceiling; any test that needs a low limit overrides the
# setting explicitly, which still wins.
TESTING = "test" in sys.argv
_throttle_scale = 1000 if TESTING else 1

THROTTLE_LOGIN_LIMIT = int(os.environ.get("THROTTLE_LOGIN_LIMIT", str(8 * _throttle_scale)))
THROTTLE_LOGIN_WINDOW = int(os.environ.get("THROTTLE_LOGIN_WINDOW", "900"))
THROTTLE_LOGIN_IP_LIMIT = int(os.environ.get("THROTTLE_LOGIN_IP_LIMIT", str(30 * _throttle_scale)))
THROTTLE_REGISTER_LIMIT = int(os.environ.get("THROTTLE_REGISTER_LIMIT", str(20 * _throttle_scale)))
THROTTLE_REGISTER_WINDOW = int(os.environ.get("THROTTLE_REGISTER_WINDOW", "3600"))
THROTTLE_VERIFY_LIMIT = int(os.environ.get("THROTTLE_VERIFY_LIMIT", str(6 * _throttle_scale)))
THROTTLE_VERIFY_WINDOW = int(os.environ.get("THROTTLE_VERIFY_WINDOW", "900"))
THROTTLE_RESET_LIMIT = int(os.environ.get("THROTTLE_RESET_LIMIT", str(5 * _throttle_scale)))
THROTTLE_RESET_WINDOW = int(os.environ.get("THROTTLE_RESET_WINDOW", "3600"))
TRUST_PROXY_HEADERS = os.environ.get("TRUST_PROXY_HEADERS", "False").lower() in ("true", "1", "yes")

# Expensive work (PDF parse + OCR + optional cloud extraction) is throttled per
# user in addition to the credit system.
THROTTLE_UPLOAD_LIMIT = int(os.environ.get("THROTTLE_UPLOAD_LIMIT", str(12 * _throttle_scale)))
THROTTLE_UPLOAD_WINDOW = int(os.environ.get("THROTTLE_UPLOAD_WINDOW", "3600"))

# A blocked caller is told to wait a little, then twice as long, and so on --
# never a permanent lockout, and never a retry that succeeds instantly.
THROTTLE_BACKOFF_BASE = int(os.environ.get("THROTTLE_BACKOFF_BASE", "5"))
THROTTLE_BACKOFF_MAX = int(os.environ.get("THROTTLE_BACKOFF_MAX", "900"))

# Upload ceilings. Lower them on a small VPS; every check reads these values, so
# the form error and the server-side cap can never disagree.
MAX_UPLOAD_PDF_MB = int(os.environ.get("MAX_UPLOAD_PDF_MB", "25"))
MAX_LIBRARY_PDF_MB = int(os.environ.get("MAX_LIBRARY_PDF_MB", "50"))
MAX_UPLOAD_IMAGE_MB = int(os.environ.get("MAX_UPLOAD_IMAGE_MB", "8"))

# Django's own admin has no second factor, so it is off by default in
# production; the founder console (TOTP step-up) is the privileged interface.
# Set ENABLE_DJANGO_ADMIN=True when you really need it, and put it behind an
# address allowlist or a private path.
ENABLE_DJANGO_ADMIN = os.environ.get(
    "ENABLE_DJANGO_ADMIN", "True" if (DEBUG or TESTING) else "False"
).lower() in ("true", "1", "yes")
DJANGO_ADMIN_PATH = (os.environ.get("DJANGO_ADMIN_PATH", "admin").strip("/") or "admin")

if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # Django answers plain-HTTP requests with a redirect to https, so a proxy
    # that stops sending X-Forwarded-Proto cannot quietly serve the site over
    # http. Only switched on behind a trusted proxy: without it Django would
    # redirect its own proxy-to-app requests and loop forever. Health checks
    # stay reachable over http for the load balancer.
    _ssl_redirect_default = "True" if TRUST_PROXY_HTTPS and not TESTING else "False"
    SECURE_SSL_REDIRECT = os.environ.get(
        "SECURE_SSL_REDIRECT", _ssl_redirect_default
    ).lower() in ("true", "1", "yes")
    SECURE_REDIRECT_EXEMPT = [r"^healthz/?$"]


# ------------------------------------------------------------------------------
# LOGGING
# ------------------------------------------------------------------------------
# Everything goes to stdout/stderr, which systemd (or the platform) already
# captures. Two deliberate choices:
#   * django.db.backends is quiet: when DEBUG=True Django prints every SQL
#     statement *with its parameters*, which would write emails, answer keys and
#     password-reset tokens into the log.
#   * request errors are logged by message only; the traceback stays in the
#     server log, never in the response.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "stream": "ext://sys.stderr",
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.db.backends": {"handlers": [], "level": "WARNING", "propagate": False},
        "django.utils.autospec": {"handlers": [], "level": "WARNING", "propagate": False},
    },
}

# Optional cloud PDF extraction. Each mode is separately disabled by default.
PDF_CLOUD_ENABLED = os.environ.get("PDF_CLOUD_ENABLED", "False").lower() in ("true", "1", "yes")
PDF_GEMINI_ENABLED = os.environ.get("PDF_GEMINI_ENABLED", "False").lower() in ("true", "1", "yes")
MATHPIX_APP_ID = os.environ.get("MATHPIX_APP_ID", "")
MATHPIX_APP_KEY = os.environ.get("MATHPIX_APP_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "").strip()
# Separate model: enabling a low-cost mode must not change the Mathpix pipeline.
PDF_GEMINI_MODEL = os.environ.get("PDF_GEMINI_MODEL", "").strip()
# Separate generation settings let a budget model coexist with a premium one.
PDF_GEMINI_THINKING_LEVEL = os.environ.get("PDF_GEMINI_THINKING_LEVEL", "").strip().lower()
PDF_GEMINI_MAX_OUTPUT_TOKENS = int(os.environ.get("PDF_GEMINI_MAX_OUTPUT_TOKENS", "32768"))
# Optional per-job pacing for rate-limited accounts; not a global rate limit.
PDF_GEMINI_MIN_INTERVAL_SECONDS = float(os.environ.get("PDF_GEMINI_MIN_INTERVAL_SECONDS", "0"))
PDF_CLOUD_MAX_PAGES = int(os.environ.get("PDF_CLOUD_MAX_PAGES", "50"))
PDF_CLOUD_POLL_SECONDS = float(os.environ.get("PDF_CLOUD_POLL_SECONDS", "3"))
PDF_CLOUD_TIMEOUT_SECONDS = int(os.environ.get("PDF_CLOUD_TIMEOUT_SECONDS", "900"))
PDF_CLOUD_MAX_OUTPUT_TOKENS = int(os.environ.get("PDF_CLOUD_MAX_OUTPUT_TOKENS", "32768"))
PDF_CLOUD_THINKING_LEVEL = os.environ.get("PDF_CLOUD_THINKING_LEVEL", "").strip().lower()

# Optional Gemini answer suggestions. Separate consent is required per request.
AI_ANSWER_ENABLED = os.environ.get("AI_ANSWER_ENABLED", "False").lower() in ("true", "1", "yes")
AI_ANSWER_MODEL = os.environ.get("AI_ANSWER_MODEL", "").strip()
AI_ANSWER_MIN_CONFIDENCE = float(os.environ.get("AI_ANSWER_MIN_CONFIDENCE", "0.70"))
AI_ANSWER_MAX_OUTPUT_TOKENS = int(os.environ.get("AI_ANSWER_MAX_OUTPUT_TOKENS", "32768"))
AI_ANSWER_THINKING_LEVEL = os.environ.get("AI_ANSWER_THINKING_LEVEL", "").strip().lower()
# Optional operator-maintained estimates; blank means cost is unknown, not free.
AI_INPUT_USD_PER_MILLION = os.environ.get("AI_INPUT_USD_PER_MILLION", "")
AI_OUTPUT_USD_PER_MILLION = os.environ.get("AI_OUTPUT_USD_PER_MILLION", "")

# ------------------------------------------------------------------------------
# OPTIONAL ERROR REPORTING
# ------------------------------------------------------------------------------
# With no SENTRY_DSN nothing is imported and nothing leaves the server. Personal
# data (emails, IPs) is deliberately not attached to events.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "").strip()
SENTRY_ENVIRONMENT = os.environ.get("SENTRY_ENVIRONMENT", "production").strip() or "production"
RELEASE_VERSION = os.environ.get("RELEASE_VERSION", "").strip()
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
    except ImportError:  # optional dependency, never break startup over it
        pass
    else:
        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[DjangoIntegration()],
            environment=SENTRY_ENVIRONMENT,
            release=RELEASE_VERSION or None,
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.05")),
            send_default_pii=False,
        )
