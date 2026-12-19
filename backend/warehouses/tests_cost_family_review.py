"""عائلة التكلفة/التقييم في المخازن — بنود مراجعة ١٨/١٢/٢٠٢٦.

- [عالي] دمج رصيد AVG قديم عند تبنّي المخزن الافتراضي كان يقرأ
  `average_cost` الخام، فرصيد قيمته ٢٠٠٠ يصير ١٠٠٠ بلا أي قيد.
- [عالي] قيد التحويل بين فرعين كان على ١٢٠٠ الثابت لا حساب مخزون الصنف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalLine
from core.models import Branch
from core.services import create_fiscal_year
from retail.costing import receive_stock, stock_value
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import _adopt_legacy_stock, post_warehouse_transfer


class LegacyAvgAdoptionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-LA", name="الافتراضي", is_default=False
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف قديم",
            sku="LA-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )

    def test_merge_keeps_value_of_uninitialized_legacy_average(self):
        """رصيد غير مهيأ (قيمته سعر الشراء) + رصيد مهيأ ١٠٠ → المتوسط ١٠٠ والقيمة ٢٠٠٠."""
        legacy = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=None,
            product=self.product,
            quantity=Decimal("10"),
            average_cost=Decimal("0"),
            average_cost_initialized=False,
        )
        target = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.wh,
            product=self.product,
            quantity=Decimal("10"),
            average_cost=Decimal("100"),
            average_cost_initialized=True,
        )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2000.00"))

        _adopt_legacy_stock(self.company, self.branch, self.wh)

        target.refresh_from_db()
        self.assertFalse(Stock.objects.filter(pk=legacy.pk).exists())
        self.assertEqual(target.quantity, Decimal("20"))
        # قبل الإصلاح: (10×100 + 10×0)/20 = 50 فتصير القيمة 1000.
        self.assertEqual(target.average_cost, Decimal("100.0000"))
        self.assertTrue(target.average_cost_initialized)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2000.00"))


class TransferJournalAccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-TA", name="المصدر", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="WH-TB", name="الوجهة", is_default=True
        )
        cls.custom = ChartOfAccount.objects.create(
            company=cls.company, code="1205", name_ar="مخزون فئة خاصة", kind=ChartOfAccount.Kind.ASSET
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بفئة",
            sku="TJ-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            inventory_account=cls.custom,
        )

    def test_cross_branch_transfer_posts_to_the_product_inventory_account(self):
        """قيد التحويل على حساب مخزون الصنف لا ١٢٠٠ الثابت."""
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="tj-1",
            warehouse=self.wh_a,
        )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number="WT-TJ-1",
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=self.today,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("5"))
        transfer = post_warehouse_transfer(transfer, created_by=self.user)

        rows = JournalLine.objects.filter(
            entry__company=self.company, entry__source_type="warehouse_transfer", entry__source_id=transfer.number
        ).select_related("account")
        by_account = {}
        for row in rows:
            by_account.setdefault(row.account.code, Decimal("0"))
            by_account[row.account.code] += row.debit - row.credit
        self.assertIn("1205", by_account)
        self.assertNotIn("1200", by_account)
        # القيد متوازن: صافي ١٢٠٥ صفر (مدين الوجهة = دائن المصدر).
        self.assertEqual(by_account["1205"], Decimal("0.00"))
        self.assertEqual(sum(by_account.values()), Decimal("0.00"))
