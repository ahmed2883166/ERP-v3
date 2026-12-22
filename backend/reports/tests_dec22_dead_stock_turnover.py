"""المخزون الراكد ودوران المخزون لكل صنف — أرقام على بيانات حقيقية مصغّرة.

الشركة الاختبارية: صنفان بمخزون من فاتورتي شراء مرحّلتين (طبقات تكلفة
فعلية) ومبيعات مرحّلة (تكلفة بضاعة مباعة فعلية على 5000).

  صنف سريع: شراء 100 × 10 = 1,000 (قبل 120 يومًا) · بيع 80 (قبل 20 يومًا)
            و10 (قبل 5 أيام) = 900 تكلفة مبيعات · الرصيد 10 وحدات = 100.
  صنف راكد: شراء 50 × 20 = 1,000 (قبل 120 يومًا) بلا أي حركة بعدها.

تاريخ التقرير = اليوم: المخزون 1,100، الراكد 1,000 بنسبة 90.91%، ودوران الشركة
900 ÷ 1,100 = 0.8182 (نفس رقم شاشة النسب: لا رصيد افتتاحي فيُقرأ رصيد
آخر الفترة) ومجموع الأصناف يطابقه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reports.export_specs import REPORT_SPECS
from reports.services import dead_stock_report, inventory_turnover_report
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse


class DeadStockAndTurnoverTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد مخزون", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مخزون", opening_balance=0)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RKD", name="مخزن الركود", is_default=True
        )
        cls.fast = Product.objects.create(
            company=cls.company,
            name="صنف سريع",
            sku="RKD-FAST",
            purchase_price=Decimal("10"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.dead = Product.objects.create(
            company=cls.company,
            name="صنف راكد",
            sku="RKD-DEAD",
            purchase_price=Decimal("20"),
            sale_price=Decimal("60"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()
        cls._receive(cls.fast, Decimal("100"), Decimal("10"), cls.today - datetime.timedelta(days=120))
        cls._receive(cls.dead, Decimal("50"), Decimal("20"), cls.today - datetime.timedelta(days=120))
        cls._sell(cls.fast, Decimal("80"), cls.today - datetime.timedelta(days=20))
        cls._sell(cls.fast, Decimal("10"), cls.today - datetime.timedelta(days=5))
        cls.as_of = cls.today
        cls.period_from = cls.today - datetime.timedelta(days=180)

    @classmethod
    def _receive(cls, product, quantity, unit_cost, on_date):
        invoice = PurchaseInvoice.objects.create(
            company=cls.company, branch=cls.branch, supplier=cls.supplier, invoice_date=on_date
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=quantity, unit_cost=unit_cost, tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, cls.user)

    @classmethod
    def _sell(cls, product, quantity, on_date):
        invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            invoice_date=on_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=quantity, unit_price=Decimal("90"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=cls.user)

    # ————— المخزون الراكد —————

    def test_dead_stock_lists_only_items_without_movement_for_the_threshold(self):
        report = dead_stock_report(self.company, days=90, as_of=self.as_of)
        self.assertEqual(report["threshold_days"], 90)
        self.assertEqual(report["count"], 1)
        row = report["rows"][0]
        self.assertEqual(row["product_name"], "صنف راكد")
        self.assertEqual(Decimal(row["quantity"]), Decimal("50"))
        self.assertEqual(row["value"], "1000.00")
        # آخر حركة = استلام قبل 120 يومًا.
        self.assertEqual(row["days_since_last_movement"], 120)
        self.assertEqual(row["age_bucket"], "upto_180")

    def test_dead_stock_totals_and_share_tie_to_the_stock_report(self):
        report = dead_stock_report(self.company, days=90, as_of=self.as_of)
        # المخزون كله اليوم = 1,100 (10 × 10 للصنف السريع + 50 × 20).
        self.assertEqual(report["inventory_value"], "1100.00")
        self.assertEqual(report["total_value"], "1000.00")
        self.assertEqual(report["share_pct"], "90.91")
        self.assertEqual(Decimal(report["total_quantity"]), Decimal("50"))
        self.assertEqual(report["inventory_items"], 2)

    def test_dead_stock_threshold_is_respected(self):
        # 120 يومًا أقل من 180: لا صنف يبلغ الحد.
        report = dead_stock_report(self.company, days=180, as_of=self.as_of)
        self.assertEqual(report["count"], 0)
        self.assertEqual(report["total_value"], "0.00")
        # وحد 30 يومًا: الراكد وحده (السريع تحرّك قبل 5 أيام).
        report_30 = dead_stock_report(self.company, days=30, as_of=self.as_of)
        self.assertEqual(report_30["count"], 1)
        self.assertEqual(report_30["total_value"], "1000.00")

    # ————— دوران المخزون —————

    def test_inventory_turnover_per_item_uses_posted_cogs_and_layer_values(self):
        report = inventory_turnover_report(self.company, datetime.date(2026, 1, 1), self.as_of)
        rows = {row["sku"]: row for row in report["rows"]}
        fast = rows["RKD-FAST"]
        # 900 تكلفة مبيعات · لا رصيد افتتاحي للصنف فأساس المتوسط رصيد آخر
        # الفترة (100) — نفس قاعدة شاشة النسب.
        self.assertEqual(fast["cogs"], "900.00")
        self.assertEqual(fast["opening_value"], "0.00")
        self.assertEqual(fast["closing_value"], "100.00")
        self.assertEqual(fast["average_value"], "100.00")
        self.assertIn("لا رصيد افتتاحي", fast["average_basis_ar"])
        self.assertEqual(fast["turnover"], "9.0000")
        # 181 يومًا ÷ 9 = 20.11.
        self.assertEqual(fast["days_on_hand"], "20.11")
        dead = rows["RKD-DEAD"]
        self.assertEqual(dead["cogs"], "0.00")
        self.assertIsNone(dead["turnover"])
        self.assertIn("لا تكلفة مبيعات", dead["reason_ar"])

    def test_company_turnover_matches_the_ratios_screen_and_items_reconcile(self):
        report = inventory_turnover_report(self.company, datetime.date(2026, 1, 1), self.as_of)
        self.assertEqual(report["period_days"], 181)
        company = report["company_totals"]
        # نفس مكوّنات شاشة النسب: 900 ÷ متوسط المخزون. لا رصيد افتتاحي
        # للشركة في 31 ديسمبر 2025، فالأساس رصيد آخر الفترة 1,100.
        self.assertEqual(company["cogs"], "900.00")
        self.assertEqual(company["average_inventory"], "1100.00")
        self.assertEqual(company["turnover"], "0.8182")
        self.assertEqual(company["days_on_hand"], "221.22")
        items = report["item_totals"]
        self.assertEqual(items["cogs"], "900.00")
        self.assertEqual(items["average_inventory"], "1100.00")
        # مجموع الأصناف يطابق الإجمالي على هذه البيانات — الفرق صفر.
        self.assertEqual(report["reconciliation"]["cogs_difference"], "0.00")
        self.assertEqual(report["reconciliation"]["average_inventory_difference"], "0.00")

    # ————— الربط بالواجهة والتصدير —————

    def test_endpoints_and_export_specs_are_registered(self):
        self.assertEqual(reverse("dead-stock"), "/api/reports/dead-stock/")
        self.assertEqual(reverse("inventory-turnover"), "/api/reports/inventory-turnover/")
        self.assertIn("dead-stock", REPORT_SPECS)
        self.assertIn("inventory-turnover", REPORT_SPECS)
