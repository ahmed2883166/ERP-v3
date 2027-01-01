"""الشيك بعد التحصيل غير قابل للتعديل (فئة العيوب ٣).

قبل التحصيل يُعدَّل الشيك (اسم البنك، الرقم، المبلغ). بعد التحصيل له قيد
وأثر على ١١٠٠/البنك، فالتعديل مرفوض — يُعكس التحصيل أو يُستبدل الشيك.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequePostedImmutableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل شيكات", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الشيكات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-31-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=datetime.date(2026, 12, 1),
            due_date=datetime.date(2026, 12, 15),
            customer=self.customer,
            allocate_to_balance=True,
            branch=self.branch,
            created_by=self.user,
        )

    def test_pending_cheque_amount_editable(self):
        cheque = self._cheque()
        resp = self.client.patch(f"/api/cheques/cheques/{cheque.pk}/", {"amount": "1200"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("1200.00"))

    def test_cleared_cheque_amount_edit_rejected(self):
        cheque = self._cheque()
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=datetime.date(2026, 12, 15),
            confirm_negative_treasury=True,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        resp = self.client.patch(f"/api/cheques/cheques/{cheque.pk}/", {"amount": "999"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("1000.00"))
