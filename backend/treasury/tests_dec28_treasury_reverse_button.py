"""بند ٩ — عكس حركة خزينة يدوية: الزرار وحالة العكس في القائمة.

العيب على الكود:
- `treasury/views.py:462` فيه `reverse` endpoint جاهز، لكن شاشة الخزينة
  كانت تعكس التحويلات (`Treasury.tsx:409`) وحركات العملة (`:592`) فقط؛
  القبض/الصرف اليدوي المتسجل من نفس الشاشة (`:478`) ما كانش له أي زرار.
- والقائمة ما كانتش تعرف حالة العكس أصلًا: `TreasuryTransaction` مالوش FK
  لقيد العكس، والربط عبر `JournalEntry(reversal_of=قيد الحركة)`.

الإصلاح:
- annotation واحد في `get_queryset` يقرأ رقم قيد العكس للصفحة كلها (لا
  استعلام لكل صف).
- المسلسل يعرض `reversal_journal_number` و`is_reversed` و`can_reverse`؛
  والزرار يظهر للحركة اليدوية المرحّلة غير المعكوسة فقط — حركة المستند
  تُعكس من مستندها (`treasury/services.py:1538`).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount

TX_URL = "/api/treasury/transactions/"


class TreasuryReverseButtonTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # make_company() ترجع (الشركة، المستخدم) — الفرع من فروح الشركة.
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("500"),
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, amount="100"):
        resp = self.client.post(
            TX_URL,
            {
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "amount": amount,
                "transaction_date": str(datetime.date.today()),
                "description": "قبض نقدي",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _row(self, tx_id):
        resp = self.client.get(TX_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        # القائمة مُصفَّحة على مستوى المشروع: {count, results}.
        payload = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        rows = [row for row in payload if row["id"] == tx_id]
        self.assertEqual(len(rows), 1, "الحركة مش ظاهرة في القائمة")
        return rows[0]

    def test_manual_posted_movement_can_be_reversed(self):
        tx_id = self._create()
        row = self._row(tx_id)
        self.assertFalse(row["is_reversed"])
        self.assertIsNone(row["reversal_journal_number"])
        self.assertTrue(row["can_reverse"], "الحركة اليدوية المرحّلة لازم يظهر لها زرار عكس")

    def test_reversed_movement_shows_the_reversal_entry(self):
        tx_id = self._create()
        resp = self.client.post(f"{TX_URL}{tx_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = self._row(tx_id)
        self.assertTrue(row["is_reversed"])
        self.assertIsNotNone(row["reversal_journal_number"])
        self.assertFalse(row["can_reverse"], "الحركة المعكوسة مايتعرضش لها زرار عكس تاني")

    def test_document_owned_movement_has_no_reverse_button(self):
        """حركة قيدها موسوم بمصدر مستند: تُعكس من المستند لا من الخزينة."""
        tx_id = self._create()
        from treasury.models import TreasuryTransaction

        txn = TreasuryTransaction.objects.get(pk=tx_id)
        journal = txn.journal_entry
        journal.source_type = "custody_settlement"
        journal.save(update_fields=["source_type"])
        row = self._row(tx_id)
        self.assertFalse(row["can_reverse"])

    def test_reversal_is_logged_in_audit(self):
        from audit.models import AuditLog

        tx_id = self._create()
        self.client.post(f"{TX_URL}{tx_id}/reverse/", {}, format="json")
        self.assertTrue(
            AuditLog.objects.filter(resource_type="treasury_transaction", object_id=tx_id, action="reverse").exists()
        )
