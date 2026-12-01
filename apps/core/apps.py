from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "Core & Public Portal"

    def ready(self):
        from . import checks  # noqa: F401 -- registers the start-up warnings
        from . import signals  # noqa: F401 -- connects the successful-sign-in receiver
        _ensure_runtime_dirs()


def _ensure_runtime_dirs():
    """Create the upload folders once, at start-up.

    A fresh clone (or a new server) has no ``media/`` or ``private_practice/``
    because empty folders are not tracked by git, and every upload then fails
    with a storage error that looks like a bug. Creating them here keeps the
    first upload working; a read-only filesystem is left alone so the deploy
    check can report it.
    """
    from pathlib import Path

    from django.conf import settings

    for configured in (getattr(settings, "MEDIA_ROOT", None),
                       getattr(settings, "PRIVATE_PRACTICE_ROOT", None)):
        if not configured:
            continue
        try:
            Path(configured).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

