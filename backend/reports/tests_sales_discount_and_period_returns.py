"""خصم المستند في تقرير المنتج، والمرتجعات في تقرير المبيعات حسب الفترة.

1) sales_by_product كان يعرض إجمالي البنود قبل خصم المستند: فاتورة
   بنودها 1,000 وخصمها 100 تُرحَّل بإيراد 900 ويقول التقرير 1,000،
   فيتغير ترتيب الأكثر مبيعًا في اللوحة.
2) sales_by_period كان يبني صفوفه من فواتير البيع وحدها، فلا يخصم
   مرتجعًا في نفس الفترة، ولا يظهر مرتجعًا لفترة سابقة إطلاقًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import dashboard_summary, sales_by_period, sales_by_product
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    post_sales_return,
    submit_sales_invoice,
)
from retail.tests import make_approver


class SalesReportDiscountAndReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)
        self.prev_day = self.month_start - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.a = self._product("A-1", "صنف أ")
        self.b = self._product("B-1", "صنف ب")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _product(self, sku, name):
        product = Product.objects.create(
            company=self.company,
            name=name,
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("100"))
        return product

    def _invoice(self, lines, invoice_date=None, discount="0", number="INV-1"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=invoice_date or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            discount_total=Decimal(discount),
        )
        created = []
        for product, quantity, price in lines:
            created.append(
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal(quantity),
                    unit_price=Decimal(price),
                    tax_rate=Decimal("0"),
                )
            )
        invoice.subtotal = sum((line.line_total for line in created), Decimal("0"))
        invoice.tax_total = Decimal("0")
        invoice.total = invoice.subtotal - Decimal(discount)
        invoice.total_fc = invoice.total
        invoice.discount_total_fc = Decimal(discount)
        invoice.save(update_fields=["subtotal", "tax_total", "total", "total_fc", "discount_total_fc"])
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice, created

    def _return(self, invoice, line, quantity, return_date, number="SR-1", discount="0"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=number,
            return_date=return_date,
            discount_total=Decimal(discount),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=line.product,
            invoice_line=line,
            quantity=Decimal(quantity),
            unit_price=line.unit_price,
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        return ret

    # -- 1) خصم المستند ----------------------------------------------------
    def test_product_report_shows_net_revenue_after_document_discount(self):
        self._invoice([(self.a, "6", "100"), (self.b, "4", "100")], discount="100")
        result = sales_by_product(self.company, self.month_start, self.today)
        rows = {row["sku"]: row for row in result["rows"]}
        self.assertEqual(Decimal(rows["A-1"]["revenue"]), Decimal("540.00"))
        self.assertEqual(Decimal(rows["B-1"]["revenue"]), Decimal("360.00"))
        self.assertEqual(Decimal(result["total_revenue"]), Decimal("900.00"))

    def test_discount_allocation_keeps_every_cent(self):
        # 3 بنود إجماليها 1,000.00 وخصم 100.01: مجموع الحصص = الخصم بالضبط
        # (تقريب كل حصة على حدة بلا أكبر البواقي يترك 899.98 أو 900.00).
        third = self._product("C-1", "صنف ج")
        self._invoice(
            [(self.a, "1", "333.33"), (self.b, "1", "333.33"), (third, "1", "333.34")],
            discount="100.01",
        )
        result = sales_by_product(self.company, self.month_start, self.today)
        revenues = sum((Decimal(row["revenue"]) for row in result["rows"]), Decimal("0"))
        self.assertEqual(revenues, Decimal("899.99"))
        self.assertEqual(Decimal(result["total_revenue"]), Decimal("899.99"))

    def test_top_products_order_follows_net_not_gross(self):
        # أ: 600 بخصم 200 → صافي 400. ب: 500 بلا خصم → 500. الترتيب بالإجمالي
        # كان يضع أ أولًا، وبالصافي الصحيح ب أولًا.
        self._invoice([(self.a, "6", "100")], discount="200", number="INV-A")
        self._invoice([(self.b, "5", "100")], number="INV-B")
        top = dashboard_summary(self.company, branch=self.branch)["top_products"]
        self.assertEqual([row["sku"] for row in top], ["B-1", "A-1"], top)
        self.assertEqual(Decimal(top[0]["revenue"]), Decimal("500.00"))
        self.assertEqual(Decimal(top[1]["revenue"]), Decimal("400.00"))

    # -- 2) تقرير المبيعات حسب الفترة --------------------------------------
    def test_period_report_deducts_same_period_return(self):
        invoice, lines = self._invoice([(self.a, "10", "100")])
        self._return(invoice, lines[0], "3", self.today)
        result = sales_by_period(self.company, self.month_start, self.today)
        row = result["rows"][0]
        self.assertEqual(Decimal(row["invoices_total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["returns_total"]), Decimal("300.00"))
        self.assertEqual(Decimal(row["total"]), Decimal("700.00"))
        self.assertEqual(Decimal(result["total"]), Decimal("700.00"))

    def test_return_lands_in_its_own_period_not_the_invoice_period(self):
        invoice, lines = self._invoice([(self.a, "10", "100")], invoice_date=self.prev_day)
        self._return(invoice, lines[0], "2", self.today)

        prev_start = self.prev_day.replace(day=1)
        previous = sales_by_period(self.company, prev_start, self.prev_day)
        self.assertEqual(len(previous["rows"]), 1, previous)
        self.assertEqual(Decimal(previous["rows"][0]["total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(previous["rows"][0]["returns_total"]), Decimal("0.00"))

        current = sales_by_period(self.company, self.month_start, self.today)
        self.assertEqual(len(current["rows"]), 1, current)
        self.assertEqual(Decimal(current["rows"][0]["invoices_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(current["rows"][0]["returns_total"]), Decimal("200.00"))
        self.assertEqual(Decimal(current["rows"][0]["total"]), Decimal("-200.00"))
        self.assertEqual(Decimal(current["total"]), Decimal("-200.00"))
