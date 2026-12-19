"""M-090: نوع حركة «تلف» مصنّف — التلف منفصل عن فروقات الجرد.

قبل الإصلاح: كل عجز يُصرَف `ADJUSTMENT_LOSS` «تسوية (عجز)» سواء كان
فرق عدّ في الجرد أو بضاعة تالفة، فلا تقرير يعرف كم خسرنا من التلف
وكم من فرق جرد، ولا أحد يفرّق بينهما في دفتر الحركة.

الإصلاح: تسوية نوعها `DAMAGE` («تلف») تُصرَف بحركة `DAMAGE`، والقيد
يبقى على 5200 فروقات جرد المخزون (لا حساب جديد في الدليل) — التصنيف
في نوع الحركة هو ما يفرّقه في التقارير. وتسوية التلف شطب فقط: زيادة
فيها تُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockMovement
from retail.services import post_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse

DAY = datetime.date(2026, 12, 31)


class DamageKindTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="DM1", name="مخزن", is_default=True
        )

    def setUp(self):
        self.wh.refresh_from_db()

    def _product(self, sku="DMG-1"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.NONE,
        )

    def _stock(self, product, quantity="10", unit_cost="50"):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            warehouse=self.wh,
            movement_date=DAY,
            created_by=self.user,
        )

    def _adjustment(self, product, *, system, counted, kind):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            adjustment_date=DAY,
            kind=kind,
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product,
            system_quantity=Decimal(str(system)),
            counted_quantity=Decimal(str(counted)),
        )
        return post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.wh)

    def _debits(self, entry):
        rows = {}
        for line in entry.lines.select_related("account"):
            if line.debit:
                rows[line.account.code] = rows.get(line.account.code, Decimal("0")) + line.debit
        return rows

    def test_damage_adjustment_posts_a_damage_movement(self):
        product = self._product()
        self._stock(product)

        adjustment = self._adjustment(product, system=10, counted=8, kind=StockAdjustment.Kind.DAMAGE)

        movement = StockMovement.objects.filter(
            product=product, source_type="stock_adjustment", source_id=adjustment.number
        ).get()
        self.assertEqual(movement.kind, StockMovement.Kind.DAMAGE)
        self.assertEqual(movement.quantity, Decimal("-2"))
        # القيد كما هو: مدين 5200 فروقات جرد المخزون بتكلفة التالف.
        self.assertEqual(self._debits(adjustment.journal_entry).get("5200"), Decimal("100.00"))
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=product).quantity, Decimal("8")
        )

    def test_count_shortage_stays_an_adjustment_loss(self):
        product = self._product("DMG-2")
        self._stock(product)

        adjustment = self._adjustment(product, system=10, counted=8, kind=StockAdjustment.Kind.COUNT)

        movement = StockMovement.objects.filter(
            product=product, source_type="stock_adjustment", source_id=adjustment.number
        ).get()
        self.assertEqual(movement.kind, StockMovement.Kind.ADJUSTMENT_LOSS)

    def test_damage_adjustment_refuses_a_gain(self):
        product = self._product("DMG-3")
        self._stock(product)

        with self.assertRaises(ValueError) as ctx:
            self._adjustment(product, system=10, counted=12, kind=StockAdjustment.Kind.DAMAGE)
        self.assertIn("تسوية التلف", str(ctx.exception))
