"""Startup checks that make an unsafe install visible immediately.

Django prints these with every ``manage.py`` command, including ``runserver``,
so a missing package is noticed at start-up instead of on the first sign-up.
"""
from django.core.checks import Tags, Warning, register


@register(Tags.security)
def argon2_hasher_check(app_configs, **kwargs):
    """Warn when new passwords are not hashed with Argon2id.

    ``PASSWORD_HASHERS`` already falls back to PBKDF2 so the site keeps working;
    this check exists so the fallback is loud rather than silent.
    """
    from django.conf import settings

    hashers = list(getattr(settings, "PASSWORD_HASHERS", []))
    if hashers and hashers[0].endswith("Argon2PasswordHasher"):
        return []
    return [
        Warning(
            "argon2-cffi is not installed, so new passwords use PBKDF2 instead of Argon2id.",
            hint="Run: pip install -r requirements.txt  (then restart the server).",
            id="core.W001",
        )
    ]
