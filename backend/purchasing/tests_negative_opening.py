"""SUP-02: رصيد افتتاحي سالب (مقدم) يُستهلك على أقدم الفواتير.

مورّد افتتاحي -10,000 (دفعة مقدمة) وفاتورة شراء 7,000 بلا دفعة
جديدة: الفاتورة مسددة بالمقدم، والصافي -3,000 يطابق 2000.
ومرآة العميل: افتتاحي دائن -10,000 وفاتورة آجلة 7,000.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import purchase_invoice_payment_map, supplier_outstanding
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, Stock
from retail.services import customer_outstanding, sales_invoice_payment_map
from retail.tests import make_approver, submit_and_approve_invoice


class NegativeOpeningAdvanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = str(datetime.date.today())
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _gl(self, code):
        agg = JournalLine.objects.filter(
            entry__company=self.company,
            account__code=code,
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    def test_supplier_debit_opening_covers_invoice(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد مقدم", opening_balance=Decimal("-10000")
        )
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "140", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.total, Decimal("7000.00"))
        status = purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(status["payment_status"], "paid")
        self.assertEqual(status["paid_amount"], Decimal("7000.00"))
        self.assertEqual(status["remaining_amount"], Decimal("0.00"))
        # الصافي يطابق الأستاذ: مقدم متبقٍّ 3,000 لصالحنا.
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("-3000.00"))
        self.assertEqual(self._gl("2000"), Decimal("-3000.00"))

    def test_supplier_advance_partial_coverage_oldest_first(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد جزئي", opening_balance=Decimal("-3000")
        )
        ids = []
        for _ in range(2):
            resp = self.client.post(
                "/api/purchasing/invoices/",
                {
                    "branch": self.branch.pk,
                    "supplier": supplier.pk,
                    "invoice_date": self.today,
                    "lines": [{"product": self.product.pk, "quantity": "40", "unit_cost": "50", "tax_rate": "0"}],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
            ids.append(resp.data["id"])
            resp = self.client.post(f"/api/purchasing/invoices/{ids[-1]}/post/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        invoices = list(PurchaseInvoice.objects.filter(pk__in=ids).order_by("id"))
        result = purchase_invoice_payment_map(self.company, invoices)
        self.assertEqual(result[ids[0]]["payment_status"], "paid")
        self.assertEqual(result[ids[0]]["remaining_amount"], Decimal("0.00"))
        self.assertEqual(result[ids[1]]["payment_status"], "partial")
        self.assertEqual(result[ids[1]]["paid_amount"], Decimal("1000.00"))
        self.assertEqual(result[ids[1]]["remaining_amount"], Decimal("1000.00"))
        self.assertEqual(supplier_outstanding(self.company, supplier), Decimal("1000.00"))
        self.assertEqual(self._gl("2000"), Decimal("1000.00"))

    def test_customer_credit_opening_covers_invoice(self):
        approver = make_approver(self.company, self.branch)
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("100"))
        customer = create_customer_with_opening(
            company=self.company, name="عميل مقدم", opening_balance=Decimal("-10000")
        )
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "70", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        invoice = SalesInvoice.objects.get(pk=invoice_id)
        status = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(status["payment_status"], "paid")
        self.assertEqual(status["paid_amount"], Decimal("7000.00"))
        self.assertEqual(status["remaining_amount"], Decimal("0.00"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("-3000.00"))
        # 1100 مدين بطبيعته: عكس إشارة _gl (دائن − مدين).
        self.assertEqual(-self._gl("1100"), Decimal("-3000.00"))
