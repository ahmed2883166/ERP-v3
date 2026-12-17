"""اختبارات حالة سداد فواتير الشراء (للعرض فقط).

تخصيص مدفوعات المورّد FIFO على فواتيره المرحّلة الأقدم أولًا؛
المرتجع المرحّل يخفّض المستحق — ولا يغيّر الترحيل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from purchasing.models import PurchaseReturn
from purchasing.services import create_supplier_payment
from purchasing.tests import make_company
from retail.models import Product


class PurchasePaymentStatusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        from partners.services import create_supplier_with_opening
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد اختبار", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _create_invoice(self, qty="10"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _post(self, invoice_id):
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _pay(self, amount):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal(amount),
            user=self.user,
            confirm_negative_treasury=True,
        )

    def _status(self, invoice_id):
        resp = self.client.get(f"/api/purchasing/invoices/{invoice_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_unpaid_then_partial_then_paid(self):
        inv = self._create_invoice()  # 10 × 50 = 500
        self._post(inv)
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "unpaid")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("500"))
        self._pay("200")
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "partial")
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("200"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("300"))
        self._pay("300")
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "paid")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("0"))

    def test_fifo_allocation_across_two_invoices(self):
        inv1 = self._create_invoice()
        inv2 = self._create_invoice()
        self._post(inv1)
        self._post(inv2)
        self._pay("600")
        d1 = self._status(inv1)
        d2 = self._status(inv2)
        self.assertEqual(d1["payment_status"], "paid")
        self.assertEqual(Decimal(d1["paid_amount"]), Decimal("500"))
        self.assertEqual(d2["payment_status"], "partial")
        self.assertEqual(Decimal(d2["paid_amount"]), Decimal("100"))
        self.assertEqual(Decimal(d2["remaining_amount"]), Decimal("400"))

    def test_purchase_return_reduces_owed(self):
        inv = self._create_invoice()
        self._post(inv)
        PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice_id=inv,
            number="PR-00001",
            return_date=datetime.date.today(),
            status=PurchaseReturn.Status.POSTED,
            total=Decimal("100"),
        )
        data = self._status(inv)
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("400"))
        self._pay("400")
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "paid")

    def test_draft_invoice_has_no_payment_status(self):
        inv = self._create_invoice()
        data = self._status(inv)
        self.assertIsNone(data["payment_status"])
