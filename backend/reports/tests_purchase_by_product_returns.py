"""المشتريات حسب المنتج: مرتجع في فترة لاحقة لفاتورته يظهر بالتاريخ الجديد.

بناء الصفوف من بنود الفواتير وحدها كان يُسقط المنتج كله من تقرير الفترة
التي وقع فيها المرتجع إذا لم تكن فيها فاتورة له (شراء 100 في نوفمبر،
مرتجع 20 في ديسمبر → تقرير ديسمبر بلا صف)، فيختفي أثر المرتجع من كل
تقرير لاحق بدل أن يظهر -20.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.tests import make_company
from reports.services import purchase_by_product
from retail.models import Product


class PurchaseByProductCrossPeriodReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد مرتجع", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مرتجع",
            sku="PB-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)
        self.prev_day = self.month_start - datetime.timedelta(days=1)

    def _invoice(self, invoice_date, qty):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(invoice_date),
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        return PurchaseInvoice.objects.get(pk=resp.data["id"])

    def _return(self, invoice, return_date, qty):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(return_date),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": qty,
                    "unit_cost": "50",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        return resp.data["id"]

    def test_return_in_later_period_shows_negative_row_in_that_period(self):
        invoice = self._invoice(self.prev_day, "100")
        self._return(invoice, self.today, "20")

        result = purchase_by_product(self.company, self.month_start, self.today)
        rows = {row["sku"]: row for row in result["rows"]}
        self.assertIn("PB-1", rows, result["rows"])
        self.assertEqual(Decimal(rows["PB-1"]["quantity"]), Decimal("-20"))
        self.assertEqual(Decimal(rows["PB-1"]["total"]), Decimal("-1000.00"))
        self.assertEqual(Decimal(result["grand_total"]), Decimal("-1000.00"))

    def test_original_period_keeps_the_purchase_untouched(self):
        invoice = self._invoice(self.prev_day, "100")
        self._return(invoice, self.today, "20")

        prev_start = self.prev_day.replace(day=1)
        result = purchase_by_product(self.company, prev_start, self.prev_day)
        rows = {row["sku"]: row for row in result["rows"]}
        self.assertEqual(Decimal(rows["PB-1"]["quantity"]), Decimal("100"))
        self.assertEqual(Decimal(rows["PB-1"]["total"]), Decimal("5000.00"))

    def test_same_period_return_nets_against_the_invoice(self):
        invoice = self._invoice(self.month_start, "100")
        self._return(invoice, self.today, "20")

        result = purchase_by_product(self.company, self.month_start, self.today)
        rows = {row["sku"]: row for row in result["rows"]}
        self.assertEqual(Decimal(rows["PB-1"]["quantity"]), Decimal("80"))
        self.assertEqual(Decimal(rows["PB-1"]["total"]), Decimal("4000.00"))
