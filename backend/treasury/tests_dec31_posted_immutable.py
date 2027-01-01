"""حركة الخزينة المرحّلة غير قابلة للتعديل (فئة العيوب ٣).

`TreasuryTransactionViewSet` لا يعرض PUT/PATCH أصلًا (`http_method_names`
= get/post)، فالحركة تُعدَّل بعكسها وإنشاء غيرها. الاختبار يثبت ذلك على
حركة مرحّلة حقيقية: الطلب يرجّع ٤٠٥، والقيد والرصيد كما هما.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class TreasuryPostedImmutableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        cls.expense = get_account(cls.company, "5100")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_posted_movement_cannot_be_edited(self):
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("250"),
            transaction_date="2026-12-10",
            description="مصروف",
            counterpart_account=self.expense,
            created_by=self.user,
            branch=self.branch,
        )
        entry_id = txn.journal_entry_id
        resp = self.client.patch(
            f"/api/treasury/transactions/{txn.pk}/",
            {"amount": "999", "transaction_date": "2026-12-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 405, resp.content)
        txn.refresh_from_db()
        self.assertEqual(txn.amount, Decimal("250.00"))
        self.assertEqual(str(txn.transaction_date), "2026-12-10")
        self.assertEqual(txn.journal_entry_id, entry_id)
        entry = JournalEntry.objects.get(pk=entry_id)
        self.assertEqual(entry.lines.get(account=self.expense).debit, Decimal("250.00"))
