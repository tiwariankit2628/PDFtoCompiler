"""Storage for the one syllabus PDF a series advertises to its students.

The syllabus is not secret, but it is also not a public media file: it is served
by `SeriesSyllabusView`, which checks the student's role and exam track first, so
the PDF is kept inside the private tree (the web server already refuses to serve
anything under PRIVATE_PRACTICE_ROOT). Setting SERIES_SYLLABUS_ROOT moves it.
"""
import os

from django.conf import settings
from django.utils.deconstruct import deconstructible

from apps.questions.private_storage import PrivatePracticeStorage


@deconstructible
class SeriesSyllabusStorage(PrivatePracticeStorage):
    @property
    def base_location(self):
        configured = getattr(settings, "SERIES_SYLLABUS_ROOT", "")
        if configured:
            return str(configured)
        return os.path.join(str(settings.PRIVATE_PRACTICE_ROOT), "series-syllabus")


series_syllabus_storage = SeriesSyllabusStorage()
