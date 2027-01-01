"""«تحليل المبيعات»: شاشة واحدة بدل ثلاث (١ يناير).

الاختبار بيحرس حاجتين بيبانوا في الرقم اللي بيتعرض:
  ١) كل صف بيحمل التكلفة ومجمل الربح وعدد المستندات، والتجميع بالعميل
     أو بالمنتج أو بالاثنين بيطلّع نفس الإجماليات.
  ٢) إجمالي عدد المستندات هو المستندات المميّزة على مستوى الفترة، مش
     مجموع الصفوف: فاتورة واحدة فيها منتجين بتظهر في صفّين عند التجميع
     بالمنتج، ومجموع الصفوف كان هيعدّها مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from reports.services import sales_analysis
from warehouses.models import Warehouse


class SalesAnalysisTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="SA-W", name="مخزن التحليل", is_default=True
        )
        cls.products = []
        for idx, (name, sku, cost) in enumerate((("منتج أ", "SA-A", "100"), ("منتج ب", "SA-B", "250")), start=1):
            product = Product.objects.create(
                company=cls.company,
                name=name,
                sku=sku,
                purchase_price=Decimal(cost),
                sale_price=Decimal(cost) * 2,
                cost_method="FIFO",
                tax_rate=Decimal("0"),
            )
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=product,
                quantity=Decimal("20"),
                unit_cost=Decimal(cost),
                warehouse=cls.warehouse,
                movement_date=cls.today,
            )
            cls.products.append(product)
        # فاتورتان، كل واحدة فيها المنتجين ⇒ ٢ فواتير و٤ سطور.
        for idx, price in ((1, "300"), (2, "400")):
            customer = create_customer_with_opening(company=cls.company, name=f"عميل {idx}", opening_balance=0)
            invoice = SalesInvoice.objects.create(
                company=cls.company,
                branch=cls.branch,
                customer=customer,
                invoice_date=cls.today,
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                status=SalesInvoice.Status.APPROVED,
            )
            for product in cls.products:
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("1"),
                    unit_price=Decimal(price),
                    tax_rate=Decimal("0"),
                )
            post_sales_invoice(invoice, created_by=cls.user)

    def test_rows_carry_cost_profit_and_document_count(self):
        report = sales_analysis(self.company, self.today, self.today, group_by="customer")

        self.assertEqual(len(report["rows"]), 2)
        by_name = {row["customer_name"]: row for row in report["rows"]}
        # فاتورة ١: سطرين بـ٣٠٠ ⇒ ٦٠٠. فاتورة ٢: سطرين بـ٤٠٠ ⇒ ٨٠٠.
        expected = {"عميل 1": ("600.00", "250.00"), "عميل 2": ("800.00", "450.00")}
        for name, (net, gross_profit) in expected.items():
            row = by_name[name]
            self.assertEqual(row["documents_count"], 1, "فاتورة واحدة لكل عميل")
            self.assertEqual(Decimal(row["net_before_tax"]), Decimal(net))
            # تكلفة السطرين: ١٠٠ + ٢٥٠ = ٣٥٠
            self.assertEqual(Decimal(row["cogs"]), Decimal("350.00"))
            self.assertEqual(Decimal(row["gross_profit"]), Decimal(gross_profit))
        self.assertEqual(Decimal(report["totals"]["net_before_tax"]), Decimal("1400.00"))
        self.assertEqual(Decimal(report["totals"]["cogs"]), Decimal("700.00"))
        self.assertEqual(Decimal(report["totals"]["gross_profit"]), Decimal("700.00"))
        self.assertEqual(report["totals"]["documents_count"], 2)

    def test_document_total_is_distinct_not_sum_of_rows(self):
        by_product = sales_analysis(self.company, self.today, self.today, group_by="product")

        self.assertEqual(len(by_product["rows"]), 2)
        by_name = {row["product_name"]: row for row in by_product["rows"]}
        for name, (net, gross_profit) in {"منتج أ": ("700.00", "500.00"), "منتج ب": ("700.00", "200.00")}.items():
            row = by_name[name]
            self.assertEqual(row["documents_count"], 2, "الفاتورتين فيهم المنتج ده")
            self.assertEqual(Decimal(row["net_before_tax"]), Decimal(net))
            self.assertEqual(Decimal(row["gross_profit"]), Decimal(gross_profit))
        # المجموع ٢ مش ٤: المستند بيتعدّ مرة واحدة مهما اتقسّم على صفوف.
        self.assertEqual(by_product["totals"]["documents_count"], 2)
        self.assertEqual(Decimal(by_product["totals"]["cogs"]), Decimal("700.00"))

    def test_both_grouping_keeps_every_number(self):
        both = sales_analysis(self.company, self.today, self.today, group_by="both")

        self.assertEqual(len(both["rows"]), 4, "عميل × منتج")
        self.assertEqual(both["totals"]["documents_count"], 2)
        self.assertEqual(Decimal(both["totals"]["gross_profit"]), Decimal("700.00"))
