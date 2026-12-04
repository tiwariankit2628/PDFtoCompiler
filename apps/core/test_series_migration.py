"""Upgrade original track purchases without leaking access to new series."""
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.utils import timezone


@override_settings(ALLOW_TEST_PAYMENT_CREDITS=True)
class MultiSeriesMigrationTests(TransactionTestCase):
    migrate_from = [("exams", "0017_classroomsession_commercial_rules"),
                    ("payments", "0008_packcheckout_creditgrant_packpayment_packrefund_and_more")]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        self.addCleanup(self.restore_latest)
        self.old = executor.loader.project_state(self.migrate_from).apps

    @staticmethod
    def restore_latest():
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_legacy_grants_pending_orders_attempts_and_results_remain_tied_to_original(self):
        User = self.old.get_model("accounts", "User")
        Series = self.old.get_model("exams", "TestSeries")
        Slot = self.old.get_model("exams", "SeriesSlot")
        Category = self.old.get_model("exams", "Category")
        Exam = self.old.get_model("exams", "Exam")
        Attempt = self.old.get_model("exams", "ExamAttempt")
        Checkout = self.old.get_model("payments", "PackCheckout")
        Grant = self.old.get_model("payments", "CreditGrant")
        Payment = self.old.get_model("payments", "PackPayment")
        Refund = self.old.get_model("payments", "PackRefund")
        student = User.objects.create(username="legacy-series-student", email="legacy-s@example.test", role="STUDENT", exam_track="jee")
        author = User.objects.create(username="legacy-series-author", email="legacy-a@example.test", role="ADMIN")
        series = Series.objects.get(track="jee")
        category = Category.objects.create(name="Legacy series", slug="legacy-series-migration")
        exam = Exam.objects.create(title="Original mock", slug="original-series-migration", category=category,
                                   creator=author, status="published", target_type="jee")
        slot = Slot.objects.get(series=series, position=2)
        slot.exam = exam; slot.save(update_fields=["exam"])
        deadline = timezone.now() + timedelta(minutes=15)
        active = Attempt.objects.create(exam=exam, student=student, status="in_progress", expires_at=deadline)
        completed = Attempt.objects.create(exam=exam, student=student, status="submitted", score_obtained=Decimal("7.00"))
        paid = Checkout.objects.create(user=student, product="series_jee", amount_paise=29900, units=1, currency="INR", status="paid")
        grant = Grant.objects.create(user=student, checkout=paid, product="series_jee", units=1, remaining=1, is_test=True)
        payment = Payment.objects.create(checkout=paid, provider_payment_id="pay_LegacySeries", amount_paise=29900, currency="INR", status="captured")
        # A recorded refund row must remain untouched; this synthetic example
        # leaves the grant active only to check that the migration never edits it.
        refund = Refund.objects.create(payment=payment, provider_refund_id="rfnd_LegacySeries", amount_paise=100)
        pending = Checkout.objects.create(user=student, product="series_jee", amount_paise=29900, units=1,
                                          currency="INR", status="created", provider_order_id="order_LegacySeries")
        ids = (student.pk, series.pk, slot.pk, active.pk, completed.pk, paid.pk, grant.pk, payment.pk, refund.pk, pending.pk)
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        executor.migrate(leaves)
        from apps.accounts.models import User as CurrentUser
        from apps.exams.models import ExamAttempt, SeriesSlot, TestSeries
        from apps.payments.models import CreditGrant, PackCheckout, PackPayment, PackRefund
        from apps.payments.packs import has_series_access
        user_id, series_id, slot_id, active_id, complete_id, paid_id, grant_id, pay_id, refund_id, pending_id = ids
        original = TestSeries.objects.get(pk=series_id)
        self.assertEqual((original.legacy_product, original.expected_tests, original.free_test_count, original.price_paise),
                         ("series_jee", 16, 1, 29900))
        self.assertEqual(SeriesSlot.objects.get(pk=slot_id).exam_id, exam.pk)
        self.assertEqual(ExamAttempt.objects.get(pk=active_id).expires_at, deadline)
        self.assertEqual(ExamAttempt.objects.get(pk=complete_id).score_obtained, Decimal("7.00"))
        self.assertEqual((PackCheckout.objects.get(pk=paid_id).series_id, PackCheckout.objects.get(pk=pending_id).series_id),
                         (series_id, series_id))
        self.assertEqual(CreditGrant.objects.get(pk=grant_id).remaining, 1)
        self.assertEqual(PackPayment.objects.get(pk=pay_id).provider_payment_id, "pay_LegacySeries")
        self.assertEqual(PackRefund.objects.get(pk=refund_id).amount_paise, 100)
        new = TestSeries.objects.create(track="jee", title="New physics series", expected_tests=2,
                                         free_test_count=0, price_paise=9900, release_mode="incremental")
        current_user = CurrentUser.objects.get(pk=user_id)
        self.assertTrue(has_series_access(current_user, original))
        self.assertFalse(has_series_access(current_user, new))
