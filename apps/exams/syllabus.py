"""Attach, validate and serve the one syllabus PDF of a test series.

A founder picks the file once, when the series is created (or later from the
series page). A student opens the series and gets the same PDF inline or as a
download, before the first paper — so nobody pays for a syllabus they have not
seen.

The file never has a URL of its own. Everything goes through a view that checks
the role and the exam track, and the stored copy lives in private storage.
"""
from __future__ import annotations

import os

from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import patch_cache_control

from .syllabus_storage import series_syllabus_storage

# A syllabus is a few pages of tables. Anything far beyond that is a paper or a
# scan of a whole book, and is rejected with a sentence the founder can act on.
MAX_SYLLABUS_BYTES = 20 * 1024 * 1024
MAX_SYLLABUS_PAGES = 80


def _reset(uploaded):
    try:
        uploaded.seek(0)
    except (AttributeError, ValueError):
        pass


def _page_count(uploaded):
    from pypdf import PdfReader
    try:
        uploaded.seek(0)
        reader = PdfReader(uploaded)
        return len(reader.pages)
    except Exception:
        raise ValidationError(
            "That file could not be read as a PDF. Re-save it as a PDF and try again.") from None
    finally:
        _reset(uploaded)


def validate_syllabus_pdf(uploaded):
    """Check the file before it is stored; returns its page count and size."""
    size = getattr(uploaded, "size", 0) or 0
    if not size:
        raise ValidationError("The syllabus file is empty.")
    if size > MAX_SYLLABUS_BYTES:
        raise ValidationError(
            f"The syllabus PDF is {size / 1048576:.1f} MB; keep it under "
            f"{MAX_SYLLABUS_BYTES // 1048576} MB.")
    uploaded.seek(0)
    head = uploaded.read(5)
    _reset(uploaded)
    if head != b"%PDF-":
        raise ValidationError("A syllabus must be a PDF file, not an image or a document.")
    pages = _page_count(uploaded)
    if pages < 1:
        raise ValidationError("That PDF has no readable pages.")
    if pages > MAX_SYLLABUS_PAGES:
        raise ValidationError(
            f"That PDF has {pages} pages; a syllabus is expected to be under "
            f"{MAX_SYLLABUS_PAGES}. Attach the schedule, not the whole booklet.")
    return {"pages": pages, "bytes": size}


def attach_syllabus(series, uploaded):
    """Store one syllabus for the series, replacing whatever was there."""
    meta = validate_syllabus_pdf(uploaded)
    previous = series.syllabus_pdf.name if series.syllabus_pdf else ""
    name = f"{(slugify(series.title) or f'series-{series.pk}')[:60]}-syllabus.pdf"
    series.syllabus_pdf.save(name, uploaded, save=False)
    series.syllabus_uploaded_at = timezone.now()
    series.syllabus_pages = meta["pages"]
    series.syllabus_bytes = meta["bytes"]
    series.save(update_fields=["syllabus_pdf", "syllabus_uploaded_at",
                               "syllabus_pages", "syllabus_bytes"])
    if previous and previous != series.syllabus_pdf.name:
        # Only once the row no longer points at the old file.
        series_syllabus_storage.delete(previous)
    return series


def clear_syllabus(series):
    """Detach the syllabus; the stored copy is removed after the commit."""
    from django.db import transaction
    name = series.syllabus_pdf.name if series.syllabus_pdf else ""
    if not name:
        return False
    series.syllabus_pdf = ""
    series.syllabus_uploaded_at = None
    series.syllabus_pages = 0
    series.syllabus_bytes = 0
    series.save(update_fields=["syllabus_pdf", "syllabus_uploaded_at",
                               "syllabus_pages", "syllabus_bytes"])
    transaction.on_commit(lambda: series_syllabus_storage.delete(name))
    return True


def syllabus_response(series, download=False):
    """Serve the stored PDF inline for reading, or as a labelled download."""
    field = series.syllabus_pdf
    if not field:
        raise Http404("This series has no syllabus PDF.")
    try:
        handle = field.open("rb")
    except (OSError, ValueError):
        raise Http404("The syllabus file is missing on the server.") from None
    stem = slugify(series.title) or f"series-{series.pk}"
    filename = f"{stem}-syllabus.pdf" if not download else f"{stem}-syllabus.pdf"
    response = FileResponse(handle, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'{"attachment" if download else "inline"}; filename="{os.path.basename(filename)}"')
    response["X-Content-Type-Options"] = "nosniff"
    # One student's access never warms a shared cache for someone else.
    patch_cache_control(response, private=True, no_store=True)
    return response
