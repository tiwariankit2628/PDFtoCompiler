"""A page-wise study library: one printed page, its questions, its progress.

The founder uploads a chapter PDF once. The server renders every page into a
private image and keeps the page's own text, so a student can read the page as
printed and answer the questions written for it. Nothing here is copied from a
question paper: a page is a unit of study, not an exam.
"""
from django.conf import settings
from django.db import models

from apps.core.exam_targets import ExamTrack
from apps.questions.private_storage import private_practice_storage


class LibraryChapter(models.Model):
    """One chapter of a book, uploaded as its own PDF."""

    class ClassLevel(models.IntegerChoices):
        ELEVEN = 11, "Class 11"
        TWELVE = 12, "Class 12"

    track = models.CharField(max_length=12, choices=ExamTrack.choices,
                             default=ExamTrack.NEET, db_index=True)
    subject = models.CharField(max_length=150, default="Biology")
    class_level = models.PositiveSmallIntegerField(choices=ClassLevel.choices,
                                                   default=ClassLevel.TWELVE)
    number = models.PositiveSmallIntegerField(help_text="Chapter number in the printed book")
    title = models.CharField(max_length=200)
    source_pdf = models.FileField(upload_to="library/chapters/%Y/%m/",
                                  storage=private_practice_storage)
    page_count = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(
        default=True, db_index=True,
        help_text="Only active chapters are listed to students.")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="library_chapters")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["track", "class_level", "number"]
        constraints = [
            models.UniqueConstraint(fields=["track", "class_level", "number"],
                                    name="library_chapter_unique_number"),
        ]

    def __str__(self):
        return f"Class {self.class_level} · Chapter {self.number} · {self.title}"


class LibraryPage(models.Model):
    """One printed page: its private image plus the text that was read from it."""

    chapter = models.ForeignKey(LibraryChapter, on_delete=models.CASCADE,
                                related_name="pages")
    sequence = models.PositiveSmallIntegerField(
        help_text="1-based position inside this chapter PDF")
    image = models.ImageField(upload_to="library/pages/%Y/%m/",
                              storage=private_practice_storage)
    text = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["chapter", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["chapter", "sequence"],
                                    name="library_page_unique_sequence"),
        ]

    def __str__(self):
        return f"{self.chapter} · page {self.sequence}"


class LibraryPageQuestion(models.Model):
    """A question written for one page, reusing the shared question bank."""

    page = models.ForeignKey(LibraryPage, on_delete=models.CASCADE, related_name="links")
    question = models.ForeignKey("questions.Question", on_delete=models.CASCADE,
                                 related_name="library_links")
    order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["page", "order", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["page", "question"],
                                    name="library_page_question_unique"),
        ]

    def __str__(self):
        return f"{self.page} · {self.question_id}"


class LibraryAnswer(models.Model):
    """The last answer a student gave for a page question."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="library_answers")
    page = models.ForeignKey(LibraryPage, on_delete=models.CASCADE,
                             related_name="answers")
    question = models.ForeignKey("questions.Question", on_delete=models.CASCADE,
                                 related_name="library_answers")
    chosen_key = models.CharField(max_length=4, blank=True)
    is_correct = models.BooleanField(default=False)
    answered_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["page", "question"]
        constraints = [
            models.UniqueConstraint(fields=["user", "question"],
                                    name="library_answer_unique_question"),
        ]

    def __str__(self):
        return f"{self.user_id} · {self.question_id} · {self.chosen_key}"
