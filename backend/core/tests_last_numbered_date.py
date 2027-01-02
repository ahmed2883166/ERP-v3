"""آخر تاريخ مُرقَّم لكل نوع مستند — /api/core/last-numbered-date/.

الشاشة تعرض «أقدم تاريخ مسموح» تحت خانة التاريخ قبل الحفظ، فلازم الجواب
يطابق حارس الترحيل نفسه: مستند بلا رقم (مسودة) لا يرفع الحد، والمستند
المُرقَّم يرفعه. النوع غير المعروف يرجع فراغًا لا خطأ: الشاشة لا تتعطّل
بسبب نوع لم يُضف بعد.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.models import CustomerReceipt
from treasury.models import TreasuryAccount


class LastNumberedDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.client_api = APIClient()
        cls.client_api.force_authenticate(user=cls.user)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )

    def _receipt(self, number, receipt_date, amount="100"):
        return CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            number=number,
            receipt_date=receipt_date,
            amount=amount,
        )

    def _get(self, kind):
        return self.client_api.get(f"/api/core/last-numbered-date/?kind={kind}")

    def test_no_documents_returns_null(self):
        response = self._get("customer_receipt")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["last_date"])

    def test_numbered_document_sets_the_floor(self):
        self._receipt("RCPT-00001", datetime.date(2026, 3, 10))
        response = self._get("customer_receipt")
        self.assertEqual(response.json()["last_date"], "2026-03-10")

    def test_unnumbered_draft_does_not_raise_the_floor(self):
        self._receipt("RCPT-00001", datetime.date(2026, 3, 10))
        # بلا رقم: مسودة لم تُرحّل، فلا تمنع سندًا أقدم منها.
        self._receipt("", datetime.date(2026, 5, 1))
        response = self._get("customer_receipt")
        self.assertEqual(response.json()["last_date"], "2026-03-10")

    def test_unknown_kind_is_empty_not_an_error(self):
        response = self._get("something_new")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["last_date"])
