"""اختبارات حالة سداد فواتير المبيعات (للعرض فقط).

المصادر: دفعات مباشرة على الفاتورة + تخصيص إيصالات العميل FIFO على
فواتيره الآجلة المرحّلة (الرصيد الافتتاحي أولًا) — ولا يغيّر الترحيل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesReturn, Stock
from retail.services import create_customer_receipt
from retail.tests import (
    make_approver,
    make_company,
    submit_and_approve_invoice,
)
from treasury.models import TreasuryAccount


class SalesPaymentStatusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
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
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()

    def _create_invoice(self, customer=None, quantity="2", payment_method="CREDIT"):
        body = {
            "branch": self.branch.pk,
            "customer": (customer or self.customer).pk,
            "payment_method": payment_method,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        if payment_method != "CREDIT":
            body["treasury_account"] = self.cash.pk
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _post(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _receipt(self, customer, amount):
        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )

    def _status(self, invoice_id):
        resp = self.client.get(f"/api/retail/invoices/{invoice_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_credit_unpaid_then_partial_then_paid(self):
        inv = self._create_invoice()
        self._post(inv)
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "unpaid")
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("0"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("200"))
        self._receipt(self.customer, "80")
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "partial")
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("80"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("120"))
        self._receipt(self.customer, "120")
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "paid")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("0"))

    def test_cash_invoice_paid_at_posting(self):
        inv = self._create_invoice(payment_method="CASH")
        self._post(inv)
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "paid")
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("200"))

    def test_fifo_allocation_across_two_invoices(self):
        inv1 = self._create_invoice()
        inv2 = self._create_invoice()
        self._post(inv1)
        self._post(inv2)
        self._receipt(self.customer, "250")
        d1 = self._status(inv1)
        d2 = self._status(inv2)
        self.assertEqual(d1["payment_status"], "paid")
        self.assertEqual(Decimal(d1["paid_amount"]), Decimal("200"))
        self.assertEqual(d2["payment_status"], "partial")
        self.assertEqual(Decimal(d2["paid_amount"]), Decimal("50"))
        self.assertEqual(Decimal(d2["remaining_amount"]), Decimal("150"))

    def test_opening_balance_consumed_before_invoices(self):
        customer = create_customer_with_opening(company=self.company, name="عميل افتتاحي", opening_balance=100)
        inv = self._create_invoice(customer=customer)
        self._post(inv)
        self._receipt(customer, "150")  # 100 للافتتاحي + 50 للفاتورة
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "partial")
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("50"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("150"))

    def test_credit_return_reduces_owed(self):
        inv = self._create_invoice()
        self._post(inv)
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice_id=inv,
            number="SR-00001",
            return_date=datetime.date.today(),
            status=SalesReturn.Status.POSTED,
            total=Decimal("50"),
        )
        data = self._status(inv)
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("150"))
        self._receipt(self.customer, "150")
        data = self._status(inv)
        # مرتجع بعد السداد: الحالة تفرّقها عن «مسدد» بلا أثر للمرتجع.
        self.assertEqual(data["payment_status"], "paid_with_return")

    def test_full_cash_return_marks_returned(self):
        inv = self._create_invoice(payment_method="CASH")
        self._post(inv)
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice_id=inv,
            number="SR-00002",
            return_date=datetime.date.today(),
            treasury_account=self.cash,
            status=SalesReturn.Status.POSTED,
            total=Decimal("200"),
        )
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "returned")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("0"))

    def test_reversed_invoice_payment_status(self):
        inv = self._create_invoice()
        self._post(inv)
        resp = self.client.post(
            f"/api/retail/invoices/{inv}/reverse/", {"reason": "إلغاء بالاتفاق مع العميل"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "reversed")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("0"))

    def test_draft_invoice_shows_the_full_amount_due(self):
        """مسودة غير مرحّلة: لا دفعات ولا تخصيصات، فالمستحق إجمالي الفاتورة.

        قبل #719 كانت ترجع `payment_status=None` و«مستحق صافي = 0»، أي كأن
        المسودة مسددة قبل الترحيل — وهو عكس ما تقوله الشاشة للمستخدم.
        """
        inv = self._create_invoice()
        data = self._status(inv)
        self.assertEqual(data["payment_status"], "unpaid")
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal(data["total"]))
