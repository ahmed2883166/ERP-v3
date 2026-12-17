"""fixes12-B: فرع/شركة منتج التحويل + قيمة فرق جرد التشغيلة بتكلفتها."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from core.services import create_company_with_setup
from retail.costing import receive_stock
from retail.models import Product, Stock, StockCountLine, StockCountSession, StockMovement, StockTransfer
from retail.services import count_session_variances, post_stock_transfer
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer


def _product(company, sku, **kw):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("150"),
        sale_price=Decimal("300"),
        tax_rate=Decimal("0"),
        **kw,
    )


class TransferProductCompanyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.other = create_company_with_setup(name="شركة أخرى")
        cls.foreign = _product(cls.other, "FOREIGN")
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def test_warehouse_transfer_foreign_product_refused_before_movement(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="WT-FOREIGN",
            transfer_date=datetime.date.today(),
        )
        transfer.lines.create(product=self.foreign, quantity=Decimal("2"))
        with self.assertRaises(ValueError):
            post_warehouse_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, WarehouseTransfer.Status.DRAFT)
        self.assertEqual(StockMovement.objects.filter(product=self.foreign).count(), 0)
        self.assertEqual(Stock.objects.filter(product=self.foreign).count(), 0)

    def test_stock_transfer_foreign_product_refused_before_movement(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number="ST-FOREIGN",
            transfer_date=datetime.date.today(),
        )
        transfer.lines.create(product=self.foreign, quantity=Decimal("2"))
        with self.assertRaises(ValueError):
            post_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.DRAFT)
        self.assertEqual(StockMovement.objects.filter(product=self.foreign).count(), 0)


class CountVarianceBatchCostTests(TestCase):
    def test_shortage_value_uses_each_batch_cost_not_product_average(self):
        company, branch, _user = make_company()
        product = _product(company, "BATCH-COST", cost_method="AVG", tracking_mode="BATCH")
        # متوسط المنتج 150، لكن التشغيلتين بتكلفتين مختلفتين فعليًا.
        receive_stock(company=company, branch=branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"))
        receive_stock(company=company, branch=branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("200"))
        batch_a = receive_batch(
            company=company,
            branch=branch,
            product=product,
            batch_number="A",
            expiry_date=None,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        batch_b = receive_batch(
            company=company,
            branch=branch,
            product=product,
            batch_number="B",
            expiry_date=None,
            quantity=Decimal("10"),
            unit_cost=Decimal("200"),
        )
        session = StockCountSession.objects.create(
            company=company, branch=branch, number="CNT-BATCH", count_date=datetime.date.today()
        )
        StockCountLine.objects.create(
            session=session,
            product=product,
            batch=batch_a,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )
        StockCountLine.objects.create(
            session=session,
            product=product,
            batch=batch_b,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )
        rows = {row["batch_number"]: row for row in count_session_variances(session)}
        self.assertEqual(rows["A"]["unit_cost"], "100.0000")
        self.assertEqual(rows["A"]["difference_value"], "-200.00")
        self.assertEqual(rows["B"]["unit_cost"], "200.0000")
        self.assertEqual(rows["B"]["difference_value"], "-400.00")
