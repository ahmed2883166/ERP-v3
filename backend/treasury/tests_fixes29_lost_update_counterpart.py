"""fixes29: تعديل حساب خزينة لا يمسح رصيدًا متزامنًا، والحساب المقابل ليس الخزينة نفسها.

1) `perform_update` كان يقرأ الصف للقفل ويحفظ الكائن القديم
   (`serializer.instance`) — و`ModelSerializer.update` بينادي `save()`
   بلا `update_fields`، فتكتب `current_balance` و`is_active` من نسخة
   أقدم من الحركة المتزامنة (lost update) ولو كان التعديل على الاسم.
2) الحساب المقابل كان يقبل حساب دليل الخزينة نفسه، فيطلع القيد مدينًا
   ودائنًا على الحساب نفسه (صافي صفر في الأستاذ) والرصيد التشغيلي
   يتحرك — فرق دائم في مطابقة الخزينة.
"""

import datetime
from decimal import Decimal

from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient, APIRequestFactory

from accounting.models import JournalEntry
from accounting.services import get_account
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .serializers import TreasuryAccountSerializer, TreasuryTransactionSerializer
from .services import post_treasury_transaction
from .views import TreasuryAccountViewSet


class TreasuryAccountLostUpdateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.today = datetime.date.today()

    def _receipt(self, amount="500"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            transaction_date=self.today,
            counterpart_account=get_account(self.company, "4000"),
            created_by=self.user,
        )

    def _view(self):
        view = TreasuryAccountViewSet()
        raw = APIRequestFactory().put("/api/treasury/accounts/", {}, format="json")
        view.action_map = {"put": "update", "patch": "partial_update"}
        view.request = view.initialize_request(raw)
        view.request.user = self.user
        view.action = "update"
        view.format_kwarg = None
        view.kwargs = {}
        return view

    def _update(self, instance, data):
        view = self._view()
        serializer = TreasuryAccountSerializer(
            instance=instance, data=data, partial=True, context={"request": view.request}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        view.perform_update(serializer)
        return serializer

    def test_concurrent_balance_survives_rename(self):
        # نسخة قديمة قُرئت قبل الحركة (رصيدها صفر) — كما يقرأها المسلسل.
        stale = TreasuryAccount.objects.get(pk=self.cash.pk)
        self.assertEqual(stale.current_balance, Decimal("0"))
        self._receipt("500")
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, Decimal("500"))

        self._update(stale, {"name": "صندوق المكتب"})

        fresh = TreasuryAccount.objects.get(pk=self.cash.pk)
        self.assertEqual(fresh.name, "صندوق المكتب")
        # الرصيد المتزامن لم يمسح.
        self.assertEqual(fresh.current_balance, Decimal("500"))

    def test_concurrent_deactivation_survives_rename(self):
        stale = TreasuryAccount.objects.get(pk=self.cash.pk)
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(is_active=False)

        self._update(stale, {"name": "صندوق المكتب"})

        fresh = TreasuryAccount.objects.get(pk=self.cash.pk)
        self.assertEqual(fresh.name, "صندوق المكتب")
        self.assertFalse(fresh.is_active)


class TreasuryCounterpartSameAccountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.same = get_account(self.company, "1000")
        self.other = get_account(self.company, "4000")
        self.today = datetime.date.today()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_service_refuses_counterpart_equal_to_treasury_account(self):
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("100"),
                transaction_date=self.today,
                counterpart_account=self.same,
                created_by=self.user,
            )
        self.assertEqual(TreasuryTransaction.objects.count(), 0)
        self.assertFalse(JournalEntry.objects.filter(source_type="treasury_transaction").exists())

    def test_api_refuses_same_counterpart_account(self):
        response = self.client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "amount": "100",
                "transaction_date": str(self.today),
                "counterpart_account": self.same.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(TreasuryTransaction.objects.count(), 0)

    def test_serializer_refuses_same_counterpart_account(self):
        request = RequestFactory().post("/api/treasury/transactions/")
        request.user = self.user
        serializer = TreasuryTransactionSerializer(
            data={
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "amount": "100",
                "transaction_date": str(self.today),
                "counterpart_account": self.same.pk,
            },
            context={"request": request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("counterpart_account", serializer.errors)

    def test_other_counterpart_account_still_posts(self):
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100"),
            transaction_date=self.today,
            counterpart_account=self.other,
            created_by=self.user,
        )
        self.assertIsNotNone(txn.journal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10100.00"))

    def test_service_error_is_drf_validation_error_in_view(self):
        # نفس المسار عبر الـview: ValueError من الخدمة يخرج 400 لا 500.
        response = self.client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": self.cash.pk,
                "kind": "PAYMENT",
                "amount": "100",
                "transaction_date": str(self.today),
                "counterpart_account": self.same.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("detail", response.data)
