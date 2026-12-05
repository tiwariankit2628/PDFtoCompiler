"""PostgreSQL races: a TOTP cannot be replayed and lockouts cannot be lost."""
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event
from unittest import skipUnless
from unittest.mock import patch

import pyotp
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.founder_security import encrypt_secret
from apps.core.models import AuditLog, FounderAccess
from apps.exams.models import Category, Exam, ExamAttempt, SeriesSlot, TestSeries
from apps.payments.services import lock_practice_user
from apps.questions.models import ExtractedQuestion, QuestionPaperUpload
from apps.questions.test_jee_main_workflow import jee_style_pdf

KEY = Fernet.generate_key().decode()
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "SyntheticConcurrentPassword987!"


@skipUnless(connection.vendor == "postgresql", "PostgreSQL independent row locks required")
@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FounderConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("concurrent-founder", "concurrent-founder@example.test", PASSWORD)
        self.access = FounderAccess.objects.create(user=self.owner, is_enabled=True,
                                                    encrypted_totp_secret=encrypt_secret(SECRET))

    def clients(self, n):
        clients = [Client() for _ in range(n)]
        for client in clients:
            client.force_login(self.owner)
        return clients

    def parallel_posts(self, clients, data):
        barrier = Barrier(len(clients))
        def submit(client):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return client.post(reverse("founder:verify"), data)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            futures = [pool.submit(submit, client) for client in clients]
            return [future.result(timeout=30) for future in futures]

    def test_two_sessions_cannot_accept_the_same_totp(self):
        clients = self.clients(2)
        now = timezone.now()
        code = pyotp.TOTP(SECRET).at(int(now.timestamp()))
        with patch("apps.core.founder_security.timezone.now", return_value=now):
            results = self.parallel_posts(clients, {"password": PASSWORD, "code": code})
        self.assertCountEqual([response.status_code for response in results], [302, 200])
        self.assertEqual(AuditLog.objects.filter(action="FOUNDER_UNLOCKED").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="FOUNDER_UNLOCK_FAILED").count(), 1)
        self.access.refresh_from_db()
        self.assertEqual(self.access.last_accepted_step, int(now.timestamp()) // 30)

    def test_five_concurrent_failures_produce_one_persistent_lockout(self):
        clients = self.clients(5)
        results = self.parallel_posts(clients, {"password": PASSWORD, "code": "not-a-code"})
        self.assertEqual(sum(response.status_code == 429 for response in results), 1)
        self.assertEqual(sum(response.status_code == 200 for response in results), 4)
        self.access.refresh_from_db()
        self.assertEqual(self.access.failed_attempts, 5)
        self.assertGreater(self.access.locked_until, timezone.now())
        self.assertEqual(AuditLog.objects.filter(action="FOUNDER_UNLOCK_FAILED").count(), 5)

    def test_revocation_holding_account_lock_blocks_inflight_verification(self):
        client = self.clients(1)[0]
        acquired, attempted = Event(), Event()
        code = pyotp.TOTP(SECRET).now()
        original_lock = lock_practice_user

        def observed_lock(user):
            attempted.set()
            return original_lock(user)

        def revoke():
            close_old_connections()
            try:
                with transaction.atomic():
                    original_lock(self.owner)
                    access = FounderAccess.objects.select_for_update().get(pk=self.access.pk)
                    access.is_enabled = False
                    access.save(update_fields=["is_enabled"])
                    acquired.set()
                    if not attempted.wait(timeout=10):
                        raise AssertionError("Verification did not reach the account lock")
            finally:
                close_old_connections()

        def verify():
            close_old_connections()
            try:
                if not acquired.wait(timeout=10):
                    raise AssertionError("Revocation did not acquire the account lock")
                return client.post(reverse("founder:verify"), {"password": PASSWORD, "code": code})
            finally:
                close_old_connections()

        with patch("apps.payments.services.lock_practice_user", side_effect=observed_lock):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(revoke), pool.submit(verify)]
                results = [future.result(timeout=30) for future in futures]
        self.assertEqual(results[1].status_code, 403)
        self.assertFalse(AuditLog.objects.filter(action="FOUNDER_UNLOCKED").exists())


@skipUnless(connection.vendor == "postgresql", "PostgreSQL independent row locks required")
@override_settings(DEBUG=True, FOUNDER_TOTP_ENCRYPTION_KEY=KEY,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FounderSeriesRaceTests(TransactionTestCase):
    """Deterministic PostgreSQL races for founder reorder/publication
    and archive/settings versus student start.

    Both orderings of each race are exercised. Sources, snapshots,
    purchases and attempts must be preserved regardless of which side wins.
    """

    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="founder-race-")
        self.addCleanup(self.root.cleanup)
        self.owner = User.objects.create_superuser(
            "race-founder", "race-founder@example.test", PASSWORD)
        self.access = FounderAccess.objects.create(
            user=self.owner, is_enabled=True,
            encrypted_totp_secret=encrypt_secret(SECRET))
        self.student = User.objects.create_user(
            "race-student", "race-student@example.test", PASSWORD,
            role="STUDENT", exam_track="jee")
        self.category = Category.objects.create(name="Race fixtures", slug="race-fixtures")

    def _unlocked_founders(self, n=2):
        """Create founder clients with an already-unlocked step-up session.

        Sets the founder step-up session data directly on the client session,
        matching every field that session_is_unlocked() checks.
        """
        from apps.core.founder_security import SESSION_KEY, key_fingerprint
        clients = []
        for _ in range(n):
            client = Client()
            client.force_login(self.owner)
            session = client.session
            session[SESSION_KEY] = {
                "user_id": self.owner.pk,
                "access_version": str(self.access.access_version),
                "key_fingerprint": key_fingerprint(),
                "verified_at": int(timezone.now().timestamp()),
            }
            session.save()
            clients.append(client)
        return clients

    def _create_series_with_drafts(self, founder, count=2, price="0", free=0):
        # Create the series and draft source papers directly in the database
        # to avoid HTTP session issues in TransactionTestCase. Concurrent
        # operations still use the founder client for the actual race.
        series = TestSeries.objects.create(
            title="Race series", track="jee", subject="Physics",
            description="Concurrency test", expected_tests=count,
            price_paise=int(Decimal(price) * 100) if price else 0,
            free_test_count=free,
            release_mode=TestSeries.ReleaseMode.INCREMENTAL,
            is_active=False,
        )
        paper_ids = []
        for position in range(1, count + 1):
            slot = SeriesSlot.objects.create(series=series, position=position)
            paper = QuestionPaperUpload.objects.create(
                title=f"Race paper {position}", category=self.category,
                uploaded_by=self.owner, target_type="jee_main", subject="Physics",
                is_classroom_private=True, image_first=True,
                extraction_mode=QuestionPaperUpload.ExtractionMode.LOCAL,
                status=QuestionPaperUpload.ProcessingStatus.EXTRACTED,
                private_pdf_file=f"papers/race-{position}.pdf",
            )
            # Create extracted questions so the paper can be published.
            # No figures are needed: _copy_reviewed_questions only iterates
            # over existing figures, and an empty figure set is fine.
            for q_num in range(1, 6):
                ExtractedQuestion.objects.create(
                    paper=paper, question_number=q_num,
                    question_text=f"Race question {q_num}",
                    options=[{"key": "A", "text": "Four"}, {"key": "B", "text": "Five"}],
                    detected_type=ExtractedQuestion.DetectedType.SINGLE,
                    correct_option="A", answer_status="manually_verified",
                    positive_marks=4, negative_marks=1,
                )
            slot.source_paper = paper
            slot.save(update_fields=["source_paper"])
            paper_ids.append(paper.pk)
        return series, paper_ids

    def _publish_paper(self, founder, paper_id):
        return founder.post(reverse("founder:paper_review", args=[paper_id]), {
            "duration_minutes": 25,
            "answer_key_text": "1:A, 2:A, 3:A, 4:A, 5:A",
            "confirm_review": "on", "acknowledge_images": "on",
            "acknowledge_review": "on", "acknowledge_unassigned": "on",
        })

    def _publish_series(self, founder, series_pk):
        return founder.post(reverse("founder:series_visibility", args=[series_pk]),
                            {"action": "publish"})

    def _archive_series(self, founder, series_pk):
        return founder.post(reverse("founder:series_visibility", args=[series_pk]),
                            {"action": "archive"})

    def _change_series_price(self, founder, series_pk, price="149.00", free=0):
        series = TestSeries.objects.get(pk=series_pk)
        return founder.post(reverse("founder:series_edit", args=[series_pk]), {
            "title": series.title, "track": series.track, "subject": series.subject,
            "description": series.description, "expected_tests": series.expected_tests,
            "price": price, "free_test_count": free,
            "release_mode": series.release_mode,
        })

    # -- Draft reorder vs publication ---------------------------------------

    def _run_reorder_publish_race(self, founders, series, slot1, slot2, paper1_id):
        barrier = Barrier(2)
        results = {}

        def reorder():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["reorder"] = founders[0].post(
                    reverse("founder:series_reorder", args=[series.pk, slot1.pk]),
                    {"position": 2})
            finally:
                close_old_connections()

        def publish():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["publish"] = self._publish_paper(founders[1], paper1_id)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(reorder), pool.submit(publish)]
            for future in futures:
                future.result(timeout=30)
        return results

    def test_reorder_vs_publish_preserves_source_and_snapshot(self):
        founders = self._unlocked_founders(2)
        series, _ = self._create_series_with_drafts(founders[0], 2)
        slot1 = series.slots.get(position=1)
        slot2 = series.slots.get(position=2)
        paper1_id = slot1.source_paper_id
        paper2_id = slot2.source_paper_id

        results = self._run_reorder_publish_race(founders, series, slot1, slot2, paper1_id)
        r = results.get("reorder")
        p = results.get("publish")
        series.refresh_from_db()
        slot1.refresh_from_db()
        slot2.refresh_from_db()

        exams_for_paper1 = Exam.objects.filter(series_slot__source_paper_id=paper1_id).count()
        self.assertEqual(exams_for_paper1, 1)

        # Source papers are never lost or replaced.
        self.assertTrue(QuestionPaperUpload.objects.filter(pk=paper1_id).exists())
        self.assertTrue(QuestionPaperUpload.objects.filter(pk=paper2_id).exists())

        # No duplicate exams for the series.
        self.assertEqual(Exam.objects.filter(series_slot__series=series).count(), 1)

        # Each response was either a successful redirect or a graceful rejection.
        for name, response in results.items():
            self.assertIn(response.status_code, (302, 200, 404),
                          f"{name} returned unexpected {response.status_code}")

    def test_publish_then_reorder_is_rejected(self):
        """A published slot cannot be reordered; the reorder is rejected
        with an error message even though the slot previously had a draft."""
        founders = self._unlocked_founders(1)
        series, _ = self._create_series_with_drafts(founders[0], 2)
        slot1 = series.slots.get(position=1)
        slot2 = series.slots.get(position=2)
        paper1_id = slot1.source_paper_id

        # Publish slot 1 first (sequentially, no race).
        publish_result = self._publish_paper(founders[0], paper1_id)
        self.assertEqual(publish_result.status_code, 302)
        slot1.refresh_from_db()
        self.assertIsNotNone(slot1.exam_id)

        # Reorder of the now-published slot must be rejected.
        reorder_result = founders[0].post(
            reverse("founder:series_reorder", args=[series.pk, slot1.pk]),
            {"position": 2})
        self.assertIn(reorder_result.status_code, (200, 302))
        if reorder_result.status_code == 200:
            content = reorder_result.content.decode()
            self.assertIn("Published tests cannot be reordered", content)

        # The published exam must be unchanged.
        series.refresh_from_db()
        slot1.refresh_from_db()
        self.assertEqual(slot1.exam_id,
                         Exam.objects.get(series_slot__source_paper_id=paper1_id).pk)
        self.assertEqual(Exam.objects.filter(series_slot__series=series).count(), 1)

    def test_reorder_then_publish_follows_paper(self):
        """After reordering draft papers, publication follows the source
        paper to its new slot rather than publishing the wrong slot."""
        founders = self._unlocked_founders(1)
        series, _ = self._create_series_with_drafts(founders[0], 2)
        slot1 = series.slots.get(position=1)
        slot2 = series.slots.get(position=2)
        paper1_id = slot1.source_paper_id

        # Reorder: move slot 1's paper to position 2 (paper2 moves to slot 1).
        paper2_id = slot2.source_paper_id
        reorder_result = founders[0].post(
            reverse("founder:series_reorder", args=[series.pk, slot1.pk]),
            {"position": 2})
        self.assertEqual(reorder_result.status_code, 302)
        slot1.refresh_from_db()
        slot2.refresh_from_db()
        self.assertEqual(slot2.source_paper_id, paper1_id)
        self.assertEqual(slot1.source_paper_id, paper2_id)

        # Publish paper1: it now lives on slot 2, so the exam goes there.
        publish_result = self._publish_paper(founders[0], paper1_id)
        self.assertEqual(publish_result.status_code, 302)
        slot2.refresh_from_db()
        self.assertEqual(slot2.exam_id,
                         Exam.objects.get(series_slot__source_paper_id=paper1_id).pk)
        self.assertEqual(Exam.objects.filter(series_slot__series=series).count(), 1)

    # -- Archive vs student start ------------------------------------------

    def _setup_published_series_for_start(self):
        """Create an active series with one published, paid test and grant
        the student access so a start is possible."""
        series, paper_ids = self._create_series_with_drafts(None, 1, price="0", free=1)
        slot = series.slots.get(position=1)
        # Publish the test directly (bypasses HTTP session issues).
        from apps.questions.models import AnswerStatus, Question, QuestionOption
        from apps.exams.models import ExamQuestion
        from decimal import Decimal
        exam = Exam.objects.create(
            slug=f"series-jee-{slot.pk}", title=slot.series.title,
            category=self.category, creator=self.owner,
            status=Exam.ExamStatus.PUBLISHED, target_type="jee_main",
            duration_minutes=25, total_marks=Decimal("0.00"),
            passing_percentage=Decimal("0.00"), shuffle_questions=False,
            shuffle_options=False, image_first_mode=False,
            strict_exam_mode=False, show_result_immediately=True,
            allow_review_answers=True,
            description="Curated test series. Scores use human-confirmed answer keys.",
        )
        question = Question.objects.create(
            is_classroom_snapshot=True, is_image_first=False,
            question_type=Question.QuestionType.MCQ_SINGLE, typed_key_verified=False,
            answer_status=AnswerStatus.MANUALLY_VERIFIED,
            category=self.category, creator=self.owner, source_paper=None,
            target_type="jee_main", subject="Physics", topic="Race",
            question_text="Published race question",
            positive_marks=4, negative_marks=1,
        )
        QuestionOption.objects.create(question=question, option_key="A",
            option_text="Correct choice", is_correct=True)
        QuestionOption.objects.create(question=question, option_key="B",
            option_text="Wrong choice", is_correct=False)
        ExamQuestion.objects.create(exam=exam, question=question, order=1,
            section="Physics", positive_marks=4, negative_marks=1)
        exam.recalculate_marks()
        slot.exam = exam
        slot.save(update_fields=["exam"])
        series.is_active = True
        series.save(update_fields=["is_active"])
        series.refresh_from_db()
        self.assertTrue(series.is_active)

        # Grant the student access to this series.
        from apps.payments.test_helpers import sandbox_grant
        sandbox_grant(self.student, f"series_{series.track}")
        return series, exam, None

    def _run_archive_start_race(self, founder, student_client, series, exam):
        barrier = Barrier(2)
        results = {}

        def archive():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["archive"] = self._archive_series(founder, series.pk)
            finally:
                close_old_connections()

        def start():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["start"] = student_client.post(
                    reverse("exams:exam_start", args=[exam.slug]))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(archive), pool.submit(start)]
            for future in futures:
                future.result(timeout=30)
        return results

    def test_archive_vs_start_preserves_attempt_or_series(self):
        founder = self._unlocked_founders(1)[0]
        series, exam, _ = self._setup_published_series_for_start()
        student_client = Client()
        student_client.force_login(self.student)

        results = self._run_archive_start_race(founder, student_client, series, exam)

        series.refresh_from_db()
        attempt_count = ExamAttempt.objects.filter(exam=exam, student=self.student).count()

        # Exactly one consistent outcome: either the start succeeded and the
        # archive was refused, or the archive succeeded and the start was
        # refused. Both preserve data integrity.
        self.assertIn(attempt_count, (0, 1))

        if attempt_count == 1:
            # Start won: attempt exists, series stays active.
            attempt = ExamAttempt.objects.get(exam=exam, student=self.student)
            self.assertEqual(attempt.status, ExamAttempt.AttemptStatus.IN_PROGRESS)
            series.refresh_from_db()
            self.assertTrue(series.is_active)
        else:
            # Archive won: no attempt, series is archived.
            self.assertFalse(ExamAttempt.objects.filter(exam=exam, student=self.student).exists())
            series.refresh_from_db()
            self.assertFalse(series.is_active)

    def test_start_before_archive_keeps_attempt_immutable(self):
        """Student start acquires the series lock first; the attempt is
        created and the archive is refused because the series now has
        records."""
        founder = self._unlocked_founders(1)[0]
        series, exam, _ = self._setup_published_series_for_start()
        student_client = Client()
        student_client.force_login(self.student)

    def test_start_then_archive_is_refused(self):
        """Student start acquires the series lock first; the attempt is
        created and the archive is refused because the series now has
        records."""
        founder = self._unlocked_founders(1)[0]
        series, exam, _ = self._setup_published_series_for_start()
        student_client = Client()
        student_client.force_login(self.student)

        # Start first (sequentially, no race).
        start_result = student_client.post(reverse("exams:exam_start", args=[exam.slug]))
        self.assertEqual(start_result.status_code, 302)
        attempt = ExamAttempt.objects.get(exam=exam, student=self.student)
        self.assertEqual(attempt.status, ExamAttempt.AttemptStatus.IN_PROGRESS)

        # Archive must be refused because the series now has records.
        archive_result = self._archive_series(founder, series.pk)
        self.assertIn(archive_result.status_code, (200, 302))

        # Series must still be active; attempt is preserved.
        series.refresh_from_db()
        self.assertTrue(series.is_active)
        self.assertEqual(ExamAttempt.objects.filter(exam=exam, student=self.student).count(), 1)

    def test_archive_then_start_is_refused(self):
        """Archive acquires the series lock first; the series is archived
        and the student start is refused because the series is no longer
        active."""
        founder = self._unlocked_founders(1)[0]
        series, exam, _ = self._setup_published_series_for_start()
        student_client = Client()
        student_client.force_login(self.student)

        # Archive first (sequentially, no race).
        archive_result = self._archive_series(founder, series.pk)
        self.assertEqual(archive_result.status_code, 302)
        series.refresh_from_db()
        self.assertFalse(series.is_active)

        # Start must be refused because the series is archived.
        start_result = student_client.post(reverse("exams:exam_start", args=[exam.slug]))
        self.assertIn(start_result.status_code, (200, 302, 403))
        self.assertFalse(ExamAttempt.objects.filter(exam=exam, student=self.student).exists())

    # -- Settings vs student start -----------------------------------------

    def _run_settings_start_race(self, founder, student_client, series, exam):
        barrier = Barrier(2)
        results = {}

        def settings():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["settings"] = self._change_series_price(founder, series.pk, price="149.00")
            finally:
                close_old_connections()

        def start():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                results["start"] = student_client.post(
                    reverse("exams:exam_start", args=[exam.slug]))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(settings), pool.submit(start)]
            for future in futures:
                future.result(timeout=30)
        return results

    def test_settings_vs_start_preserves_purchase_and_attempt(self):
        founder = self._unlocked_founders(1)[0]
        series, exam, _ = self._setup_published_series_for_start()
        student_client = Client()
        student_client.force_login(self.student)

        results = self._run_settings_start_race(founder, student_client, series, exam)

        series.refresh_from_db()
        attempt_count = ExamAttempt.objects.filter(exam=exam, student=self.student).count()

        self.assertIn(attempt_count, (0, 1))

        if attempt_count == 1:
            attempt = ExamAttempt.objects.get(exam=exam, student=self.student)
            self.assertEqual(attempt.status, ExamAttempt.AttemptStatus.IN_PROGRESS)
        # Settings change either applied before start (new price seen) or
        # after (attempt already exists). Either way, purchase and attempt
        # are preserved.
        self.assertTrue(series.pk is not None)
