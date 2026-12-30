"""مفتاح عدم تكرار الدفعة المقدمة للمورّد — ضغطة مزدوجة = دفعة واحدة.

- نفس المفتاح + نفس البيانات: الدفعة القائمة تُرجَع (200) بلا حركة خزينة ثانية.
- نفس المفتاح + بيانات مختلفة: 409 بلا ترحيل.
- بلا مفتاح: السلوك القديم كما هو (دفعتان).
- طلبان متوازيان فعلاً (threads): قيد الشركة/المفتاح يمنع الثاني، والثاني يقرأ
  الدفعة القائمة ويردّها بدل أن يرفع 500.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from partners.services import create_supplier_with_opening
from purchasing.models import SupplierAdvance
from treasury.models import TreasuryAccount, TreasuryTransaction

from .tests import make_company

URL = "/api/purchasing/supplier-advances/"


class _SupplierAdvanceFixture:
    """تهيئة مشتركة بين TestCase والسباق (TransactionTestCase)."""

    def _setup(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد دفعة مقدمة", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق دفعات مقدمة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("50000"),
        )
        # الخزينة لازم تكون ممولة في الأستاذ لا في حقل الرصيد وحده: بوابة
        # الرصيد السالب تقرأ أرصدة الحسابات، وصرف 7000 من صندوق رصيده
        # الدفتري صفر يُرفض 409. قيد افتتاحي (مدين 1000 / دائن 3100) يجعل
        # الصندوق ممولًا كما في الواقع بعد أول تحصيل.
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="تمويل افتتاحي لصندوق اختبار الدفعة المقدمة",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            created_by=self.user,
        )
        self.today = str(datetime.date.today())
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _payload(self, amount="7000", **extra):
        payload = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "advance_date": self.today,
            "amount": amount,
            "notes": "دفعة اختبار",
        }
        payload.update(extra)
        return payload


class SupplierAdvanceIdempotencyTests(_SupplierAdvanceFixture, TestCase):
    def setUp(self):
        self._setup()

    def test_same_key_replays_one_advance_and_one_treasury_transaction(self):
        payload = self._payload(idempotency_key="sadv-retry-1")
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()

        first = self.client.post(URL, payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        balance = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance

        second = self.client.post(URL, payload, format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 1)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance)

    def test_same_key_with_different_amount_is_conflict_without_second_payment(self):
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        first = self.client.post(URL, self._payload(idempotency_key="sadv-retry-2"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        balance = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance

        second = self.client.post(URL, self._payload(amount="8000", idempotency_key="sadv-retry-2"), format="json")
        self.assertEqual(second.status_code, 409, second.content)
        self.assertIn("مفتاح عدم التكرار", second.content.decode())
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 1)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, balance)

    def test_without_key_keeps_existing_create_behavior(self):
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        first = self.client.post(URL, self._payload(), format="json")
        second = self.client.post(URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.data["id"], second.data["id"])
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company).count(), 2)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before + 2)


class SupplierAdvanceIdempotencyRaceTests(_SupplierAdvanceFixture, TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    """سباق حقيقي: طلبان متوازيان بنفس المفتاح في اللحظة نفسها."""

    def setUp(self):
        self._setup()

    def test_two_parallel_requests_with_same_key_create_one_advance(self):
        payload = self._payload(idempotency_key="sadv-race-1")
        barrier = threading.Barrier(2)
        responses = []
        errors = []

        def worker():
            client = APIClient()
            client.force_authenticate(user=self.user)
            try:
                barrier.wait(timeout=10)
                responses.append(client.post(URL, payload, format="json"))
            except Exception as exc:
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertFalse(errors, errors)
        self.assertEqual(len(responses), 2)
        self.assertEqual(sorted(response.status_code for response in responses), [200, 201])
        self.assertEqual(SupplierAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 1)
