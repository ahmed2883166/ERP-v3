"""fixes29: افتراضي تحويل الخزينة DRAFT، وحساب مقابل غير صالح = 400 لا 500.

1) افتراضي `TreasuryTransfer.status` كان POSTED، فأي إنشاء من مسار لا
   يمر على `create_treasury_transfer_draft` (كود جديد/سكربت/إدارة)
   يطلّع تحويلًا «مرحّلًا» بلا قيد ولا حركة رصيد، ويرفضه `reverse`.
2) `counterpart_account` على شكل قاموس/قائمة كان يرمي TypeError من
   استعلام ORM لا يلتقطه الـview (يلتقط DoesNotExist وValueError فقط)
   فتخرج 500 بدل 400.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransfer
from .services import post_existing_treasury_transfer


class TreasuryTransferDefaultStatusTests(TestCase):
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
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.today = datetime.date.today()

    def _direct_transfer(self, amount="1000"):
        return TreasuryTransfer.objects.create(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal(amount),
            transfer_date=self.today,
            description="تحويل مباشر من الكود",
        )

    def test_direct_transfer_defaults_to_draft(self):
        transfer = self._direct_transfer()
        self.assertEqual(transfer.status, TreasuryTransfer.Status.DRAFT)
        self.assertIsNone(transfer.journal_entry)

    def test_direct_transfer_can_be_posted_afterwards(self):
        transfer = self._direct_transfer()
        posted = post_existing_treasury_transfer(transfer, created_by=self.user)
        self.assertEqual(posted.status, TreasuryTransfer.Status.POSTED)
        self.assertIsNotNone(posted.journal_entry)
        self.cash.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9000.00"))
        self.assertEqual(self.bank.current_balance, Decimal("1000.00"))


class TreasuryTransactionCounterpartTests(TestCase):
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
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()

    def _post(self, counterpart):
        return self.client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "amount": "100",
                "transaction_date": str(self.today),
                "counterpart_account": counterpart,
            },
            format="json",
        )

    def test_counterpart_as_object_is_400_not_500(self):
        response = self._post({"id": 1})
        self.assertEqual(response.status_code, 400, response.content)
        # التحقق صار في مسلسل الإدخال: رسالة الحقل بدل رسالة خدمة عامة.
        self.assertTrue(
            "counterpart_account" in response.data or "detail" in response.data,
            response.data,
        )

    def test_counterpart_as_list_is_400_not_500(self):
        response = self._post([1])
        self.assertEqual(response.status_code, 400, response.content)

    def test_counterpart_as_text_is_400_not_500(self):
        response = self._post("abc")
        self.assertEqual(response.status_code, 400, response.content)
