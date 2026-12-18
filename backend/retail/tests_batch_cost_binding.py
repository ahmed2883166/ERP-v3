"""ربط تكلفة التشغيلة بالطبقات، والجرد على تشغيلة، وعكس الرصيد الافتتاحي.

البنود ١-٣ من مسار المخزون والتكلفة (مراجعة أحمد، ١٥/١٢/٢٠٢٦):

١) StockCostLayer.batch: طبقات الاستلام تُوسم بالتشغيلة، والصرف من
   تشغيلة محددة يستهلك طبقاتها بتكلفتها هي لا أقدم طبقة في المخزن،
   والتحويل يحمل تكلفة التشغيلة ويوسم طبقات الوجهة بها.
٢) الجرد على تشغيلة: العجز يُخصم من المخازن التي فيها كمية من
   التشغيلة فعلًا (بنسبة كمياتها) لا من المخزن الافتراضي.
٣) عكس الرصيد الافتتاحي: يعيد ProductBatch و ProductSerial لا
   Stock وطبقات التكلفة فقط.
"""

import datetime
import itertools
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, consume_stock_detail, receive_stock
from retail.models import (
    Product,
    ProductBatch,
    ProductSerial,
    Stock,
    StockAdjustment,
    StockAdjustmentLine,
    StockCostLayer,
)
from retail.services import create_opening_stock, post_stock_adjustment, reverse_opening_stock
from retail.tests import make_company
from warehouses.models import Warehouse

_SEQ = itertools.count(1)


def _product(company, sku, *, method="FIFO", tracking=None):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method=method,
        tracking_mode=tracking or Product.TrackingMode.NONE,
    )


def _receive(company, branch, product, qty, cost, warehouse=None, **kw):
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        source_type="test",
        source_id=f"{product.sku}-{qty}-{cost}-{next(_SEQ)}",
        warehouse=warehouse,
        **kw,
    )


def _layer_quantity(company, branch, product, *, batch=None):
    qs = StockCostLayer.objects.filter(company=company, branch=branch, product=product, quantity__gt=0)
    if batch is not None:
        qs = qs.filter(batch=batch)
    return sum((layer.quantity for layer in qs), Decimal("0"))


class CostLayerBatchBindingTests(TestCase):
    """البند ١: طبقة التكلفة مرتبطة بالتشغيلة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _product(cls.company, "BC-1")
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BCA", name="مخزن أ", is_default=True
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.wh_a.refresh_from_db()

    def _batch(self, number="LOT-1", quantity="10"):
        return ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=number,
            quantity=Decimal(quantity),
        )

    def test_receipt_layers_are_tagged_with_batch(self):
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 10, 100, warehouse=self.wh_a, batch=batch)
        layers = StockCostLayer.objects.filter(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(layers.count(), 1)
        self.assertEqual(layers.first().batch_id, batch.pk)

    def test_consuming_named_batch_uses_its_cost_not_oldest_layer(self):
        """طبقة قديمة بـ50 وطبقة تشغيلة بـ100: الصرف من التشغيلة بـ100."""
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 10, 100, warehouse=self.wh_a, batch=batch)
        total, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=4,
            warehouse=self.wh_a,
            batch=batch,
        )
        self.assertEqual(total, Decimal("400.00"))
        self.assertEqual(len(breakdown), 1)
        self.assertEqual(breakdown[0]["batch_id"], batch.pk)
        self.assertEqual(breakdown[0]["unit_cost"], "100.0000")
        # طبقات التشغيلة نقصت 4، وطبقات المخزون غير الموسوم لم تُمس.
        self.assertEqual(_layer_quantity(self.company, self.branch, self.product, batch=batch), Decimal("6"))
        self.assertEqual(_layer_quantity(self.company, self.branch, self.product), Decimal("16"))

    def test_consuming_more_than_batch_layers_is_rejected(self):
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 3, 100, warehouse=self.wh_a, batch=batch)
        with self.assertRaisesMessage(ValueError, "غير كافية"):
            consume_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=5,
                warehouse=self.wh_a,
                batch=batch,
            )
        # الرفض لم يستهلك من الطبقات الأخرى ولا نقص رصيد المخزن.
        self.assertEqual(_layer_quantity(self.company, self.branch, self.product), Decimal("13"))
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, 13)


class BatchStockCountTests(TestCase):
    """البند ٢: الجرد على تشغيلة يخصم من مخزن التشغيلة لا الافتراضي."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _product(cls.company, "BC-2", tracking=Product.TrackingMode.BATCH)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BC1", name="الافتراضي", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="BC2", name="الثاني")
        cls.wh_c = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="BC3", name="الثالث")
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()
        self.wh_c.refresh_from_db()

    def _batch(self, number="LOT-C", quantity="10"):
        return ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=number,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
        )

    def _adjust(self, batch, *, system, counted):
        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            adjustment_date=self.today,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            batch=batch,
            system_quantity=Decimal(str(system)),
            counted_quantity=Decimal(str(counted)),
        )
        return post_stock_adjustment(adjustment, created_by=self.user)

    def test_shortage_comes_from_batch_warehouse_not_default(self):
        """رصيد 10 وفعلي 8، والتشغيلة في المخزن الثاني: العجز من الثاني."""
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 10, 100, warehouse=self.wh_b, batch=batch)
        adjustment = self._adjust(batch, system=10, counted=8)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("8")
        )
        # المخزن الافتراضي لم يُمسّ (ولا صف له أصلًا).
        self.assertFalse(Stock.objects.filter(branch=self.branch, warehouse=self.wh_a, product=self.product).exists())
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("8"))
        self.assertEqual(_layer_quantity(self.company, self.branch, self.product, batch=batch), Decimal("8"))
        self.assertEqual(adjustment.lines.get().unit_cost, Decimal("100.0000"))

    def test_shortage_spread_over_batch_warehouses_by_quantity(self):
        """تشغيلة موزعة 6 و4: عجز 5 يُخصم 3 من الأول و2 من الثاني."""
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 6, 100, warehouse=self.wh_b, batch=batch)
        _receive(self.company, self.branch, self.product, 4, 100, warehouse=self.wh_c, batch=batch)
        self._adjust(batch, system=10, counted=5)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("3")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_c, product=self.product).quantity, Decimal("2")
        )
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("5"))

    def test_shortage_rejected_only_when_batch_has_no_enough_quantity(self):
        """كمية التشغيلة 10 وطبقاتها 5 فقط: الرفض لأن المتاح في المخازن أقل."""
        batch = self._batch()
        _receive(self.company, self.branch, self.product, 5, 100, warehouse=self.wh_b, batch=batch)
        with self.assertRaisesMessage(ValueError, "المتاح 5"):
            self._adjust(batch, system=10, counted=0)
        # لا تغيّر شيء.
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("5")
        )


class OpeningStockReversalTrackingTests(TestCase):
    """البند ٣: عكس الرصيد الافتتاحي يرجّع التشغيلة والسيريالات."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()

    def test_batch_opening_reversal_restores_batch_quantity(self):
        product = _product(self.company, "BC-3", tracking=Product.TrackingMode.BATCH)
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            opening_date=self.today,
            batch_number="OP-B1",
            created_by=self.user,
        )
        batch = ProductBatch.objects.get(branch=self.branch, product=product, batch_number="OP-B1")
        self.assertEqual(batch.quantity, Decimal("10"))
        reverse_opening_stock(entry, reason="إدخال خاطئ", created_by=self.user)
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("0"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch, product=product).quantity,
            Decimal("0"),
        )
        self.assertEqual(_layer_quantity(self.company, self.branch, product), Decimal("0"))

    def test_batch_opening_creates_tagged_cost_layer(self):
        """طبقة الرصيد الافتتاحي موسومة بتشغيلته — لا طبقة مجهولة."""
        product = _product(self.company, "BC-6", tracking=Product.TrackingMode.BATCH)
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            opening_date=self.today,
            batch_number="OP-B2",
            created_by=self.user,
        )
        batch = ProductBatch.objects.get(branch=self.branch, product=product, batch_number="OP-B2")
        layer = StockCostLayer.objects.get(branch=self.branch, product=product)
        self.assertEqual(layer.batch_id, batch.pk)
        self.assertEqual(layer.quantity * layer.unit_cost, Decimal("1000"))

    def test_batch_opening_reversal_consumes_its_own_batch_layers_only(self):
        """تشغيلتان في نفس المخزن: عكس الافتتاحي يخصم طبقات تشغيلته وحدها."""
        from retail.costing import receive_stock

        product = _product(self.company, "BC-7", tracking=Product.TrackingMode.BATCH)
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="BCW", name="مخزن", is_default=True
        )
        other_batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="OP-B3",
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed-other-batch",
            warehouse=warehouse,
            batch=other_batch,
        )
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            opening_date=self.today,
            batch_number="OP-B4",
            created_by=self.user,
        )
        opening_batch = ProductBatch.objects.get(branch=self.branch, product=product, batch_number="OP-B4")
        reverse_opening_stock(entry, reason="إدخال خاطئ", created_by=self.user)
        # طبقات التشغيلة الأخرى لم تُمس، وطبقات الافتتاحي صُرفت بتكلفتها.
        self.assertEqual(_layer_quantity(self.company, self.branch, product, batch=other_batch), Decimal("10"))
        self.assertEqual(_layer_quantity(self.company, self.branch, product, batch=opening_batch), Decimal("0"))
        opening_batch.refresh_from_db()
        self.assertEqual(opening_batch.quantity, Decimal("0"))

    def test_serial_opening_reversal_removes_serials(self):
        product = _product(self.company, "BC-4", tracking=Product.TrackingMode.SERIAL)
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            opening_date=self.today,
            serial_numbers=["OP-S1", "OP-S2"],
            created_by=self.user,
        )
        self.assertEqual(ProductSerial.objects.filter(product=product).count(), 2)
        reverse_opening_stock(entry, reason="إدخال خاطئ", created_by=self.user)
        self.assertEqual(ProductSerial.objects.filter(product=product).count(), 0)

    def test_serial_opening_reversal_blocked_when_serial_no_longer_available(self):
        product = _product(self.company, "BC-5", tracking=Product.TrackingMode.SERIAL)
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            opening_date=self.today,
            serial_numbers=["OP-S3", "OP-S4"],
            created_by=self.user,
        )
        ProductSerial.objects.filter(serial_number="OP-S3").update(status=ProductSerial.Status.SOLD)
        with self.assertRaisesMessage(ValueError, "لم تعد متاحة"):
            reverse_opening_stock(entry, reason="إدخال خاطئ", created_by=self.user)
        # الرفض داخل معاملة: السيريالات والرصيد كما كانا.
        self.assertEqual(ProductSerial.objects.filter(product=product).count(), 2)
        entry.refresh_from_db()
        self.assertEqual(entry.status, entry.Status.POSTED)
