"""دفعة مقدمة مرتبطة بعقد خدمة (MH-008) من شاشة/API الإنشاء.

العقد كان حقلًا مقبولًا في `CustomerAdvanceSerializer` ثم يُسقَط في
`create()` قبل الوصول إلى الخدمة: الدفعة تُحفظ بلا عقدها، فيتجاوز تخصيصها
التلقائي حدود العقد الذي تخصه (والعقد هو ما يقيّد التخصيص داخل نطاقه).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance
from retail.tests import make_company
from services.models import ServiceContract
from treasury.models import TreasuryAccount
from accounting.services import get_account


class AdvanceContractLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل عقد", opening_balance=0)
        cls.other_customer = create_customer_with_opening(company=cls.company, name="عميل آخر", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.contract = ServiceContract.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            title="عقد صيانة",
            start_date=datetime.date(2026, 1, 1),
        )
        cls.other_contract = ServiceContract.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.other_customer,
            title="عقد عميل آخر",
            start_date=datetime.date(2026, 1, 1),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, **extra):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.cash.pk,
            "amount": "3000",
            "advance_date": str(datetime.date.today()),
        }
        body.update(extra)
        return self.client.post("/api/retail/customer-advances/", body, format="json")

    def test_advance_is_saved_with_the_contract_it_was_created_for(self):
        resp = self._post(contract=self.contract.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = CustomerAdvance.objects.get(pk=resp.data["id"])
        self.assertEqual(advance.contract_id, self.contract.pk)
        # العقد يظهر في قراءة الدفعة نفسها، فلا تُخفيه الواجهة بعد الحفظ.
        self.assertEqual(resp.data["contract"], self.contract.pk)

    def test_contract_of_another_customer_is_refused(self):
        resp = self._post(contract=self.other_contract.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("contract", resp.data)
        self.assertFalse(CustomerAdvance.objects.exists())

    def test_advance_without_contract_still_saves(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(CustomerAdvance.objects.get(pk=resp.data["id"]).contract_id)
