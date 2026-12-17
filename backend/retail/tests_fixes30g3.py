"""NRV بصفر لطريقة AVG: متوسط صفر صحيح لا يُستبدل بسعر الشراء."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from reports.services import stock_report
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import InventoryValuationAssessment, Product, Stock
from retail.services import post_nrv_assessment, reverse_nrv_assessment
from retail.tests import make_company


class NrvZeroAvgTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف AVG صفر",
            sku="NRV-Z",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def test_nrv_zero_value_report_cogs_and_1200(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="nrv-zero-receive",
        )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1000.00"))
        assessment = post_nrv_assessment(
            InventoryValuationAssessment.objects.create(
                company=self.company,
                branch=self.branch,
                product=self.product,
                number="NRV-Z-1",
                assessment_date=datetime.date.today(),
                nrv_per_unit=Decimal("0"),
            ),
            created_by=self.user,
        )
        self.assertEqual(assessment.adjustment_amount, Decimal("1000.00"))
        credit_1200 = JournalLine.objects.get(entry=assessment.journal_entry, account__code="1200").credit
        self.assertEqual(credit_1200, Decimal("1000.00"))
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.average_cost, Decimal("0"))
        self.assertTrue(stock.average_cost_initialized)
        # القيمة والتقرير صفر — لا رجوع لسعر الشراء 100.
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        report = stock_report(self.company, branch_id=self.branch.pk)
        row = next(r for r in report["rows"] if r["product_id"] == self.product.pk)
        self.assertEqual(Decimal(row["value"]), Decimal("0"))
        self.assertEqual(Decimal(row["unit_cost"]), Decimal("0"))
        # بيع وحدة بعد التخفيض الكامل: تكلفتها صفر.
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            source_type="test",
            source_id="nrv-zero-sell",
        )
        self.assertEqual(cogs, Decimal("0.00"))

    def test_nrv_zero_reversal_restores_average(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="nrv-zero-receive2",
        )
        assessment = post_nrv_assessment(
            InventoryValuationAssessment.objects.create(
                company=self.company,
                branch=self.branch,
                product=self.product,
                number="NRV-Z-2",
                assessment_date=datetime.date.today(),
                nrv_per_unit=Decimal("0"),
            ),
            created_by=self.user,
        )
        reverse_nrv_assessment(assessment, created_by=self.user)
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.average_cost, Decimal("100.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1000.00"))

    def test_uninitialized_zero_average_still_falls_back_to_purchase_price(self):
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1000.00"))
