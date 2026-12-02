"""Turn an uploaded chapter PDF into private page images and page text.

Rendering is local: PyMuPDF draws each page, no cloud service and no paid API.
The images live in the private practice storage, which has no public URL, so a
page can only be read through a view that checks the access rule.
"""
from django.conf import settings
from django.core.files.base import ContentFile

from .models import LibraryPage


def import_chapter_pages(chapter, log=None):
    """(Re)build every page row for ``chapter``. Returns (created, updated)."""
    import pymupdf as fitz

    log = log or (lambda _message: None)
    dpi = int(getattr(settings, "LIBRARY_PAGE_DPI", 140))
    with chapter.source_pdf.open("rb") as handle:
        source = handle.read()
    if not source:
        raise ValueError("The uploaded PDF is empty.")
    document = fitz.open(stream=source, filetype="pdf")
    created = updated = 0
    try:
        for index, page in enumerate(document):
            sequence = index + 1
            pixmap = page.get_pixmap(dpi=dpi)
            image = pixmap.tobytes("jpeg", jpg_quality=78)
            text = page.get_text("text").strip()
            existing = LibraryPage.objects.filter(chapter=chapter, sequence=sequence).first()
            if existing is None:
                row = LibraryPage(chapter=chapter, sequence=sequence, text=text)
                row.image.save(f"chapter-{chapter.pk}-page-{sequence}.jpg",
                               ContentFile(image), save=False)
                row.save()
                created += 1
            else:
                # Read again: the file may have been replaced with a new edition.
                if not existing.image:
                    existing.image.save(f"chapter-{chapter.pk}-page-{sequence}.jpg",
                                        ContentFile(image), save=False)
                existing.text = text
                existing.save(update_fields=["text", "image"])
                updated += 1
        chapter.page_count = document.page_count
        chapter.save(update_fields=["page_count"])
    finally:
        document.close()
    log(f"Rendered {created + updated} page(s) at {dpi} dpi "
        f"({created} new, {updated} refreshed).")
    return created, updated


def page_text_for_pdf(source_bytes, page_number):
    """Small helper for tests and previews: the text of one page, 1-based."""
    import pymupdf as fitz

    document = fitz.open(stream=source_bytes, filetype="pdf")
    try:
        return document[page_number - 1].get_text("text").strip()
    finally:
        document.close()
