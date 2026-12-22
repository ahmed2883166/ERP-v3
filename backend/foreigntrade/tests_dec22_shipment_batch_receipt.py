"""استلام شحنة استيراد فيها صنف متتبّع بالتشغيلة.

قبل هذا البند كان الاستلام يُرفض كله لوجود أي صنف متتبّع، لأن بند الشحنة لا
يحمل رقم تشغيلة ولا تاريخ صلاحية. الآن البند يحمل بيانات التشغيلة، والاستلام
يولّد التشغيلات من الشحنة نفسها (نفس مسار فاتورة الشراء وإذن الاستلام):
طبقة تكلفة موسومة بالتشغيلة، رصيد تشغيلة بتكلفة الوحدة الواقعة، وقيد متوازن.

الأرقام مكتوبة صريحة في كل اختبار: شحنة ١٠٠ × ١٠ دولار × ٥٠ = ٥٠٬٠٠٠
+ شحن ١٬٠٠٠ + جمارك ٥٠٠ = ٥١٬٥٠٠ ← تكلفة الوحدة الواقعة ٥١٥.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum

from accounting.models import JournalLine
from foreigntrade.models import Shipment, ShipmentCost, ShipmentLine
from foreigntrade.services import receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase
from retail.costing import stock_value
from retail.models import Product, ProductBatch, Stock, StockCostLayer
from retail.tracking import consume_batch_fifo, validate_batch_for_sale


def _balances(company, code):
    row = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


class ShipmentBatchReceiptTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.batch_product = Product.objects.create(
            company=self.company,
            name="صنف مستورد بتشغيلة",
            sku="IMP-BATCH-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _shipment(self, lines):
        """شحنة جاهزة للاستلام ببنود محددة [(منتج, كمية, سعر, بيانات تشغيلة)]."""
        shipment = self.make_shipment()
        shipment.lines.all().delete()
        for row in lines:
            product, quantity, unit_price = row[0], row[1], row[2]
            batch = row[3] if len(row) > 3 else {}
            ShipmentLine.objects.create(
                shipment=shipment,
                product=product,
                quantity=Decimal(quantity),
                unit_price=Decimal(unit_price),
                **batch,
            )
        return shipment

    def _batch_line(self, **overrides):
        data = {
            "batch_number": "B-2026-01",
            "production_date": datetime.date(2026, 1, 1),
            "expiry_date": datetime.date(2027, 1, 1),
        }
        data.update(overrides)
        return data

    # ---------------------------------------------------------- استلام سليم
    def test_receipt_creates_batch_with_landed_cost_and_balanced_journal(self):
        shipment = self._shipment([(self.batch_product, "100", "10", self._batch_line())])
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(shipment.status, Shipment.Status.CLEARED)
        line = shipment.lines.get()
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))

        batch = ProductBatch.objects.get(
            company=self.company, branch=self.branch, product=self.batch_product, batch_number="B-2026-01"
        )
        self.assertEqual(batch.quantity, Decimal("100.000"))
        self.assertEqual(batch.expiry_date, datetime.date(2027, 1, 1))
        # تكلفة التشغيلة هي التكلفة الواقعة (شحن وجمارك داخل قيمة المخزون).
        self.assertEqual(batch.unit_cost, Decimal("515.0000"))

        # الطبقات موسومة بالتشغيلة ومجموع قيمتها قيمة الاستلام بالقرش.
        layers = StockCostLayer.objects.filter(
            company=self.company, product=self.batch_product, source_type="foreigntrade_shipment"
        )
        self.assertTrue(layers.exists())
        self.assertFalse(layers.exclude(batch=batch).exists())
        layers_value = sum((layer.quantity * layer.unit_cost for layer in layers), Decimal("0"))
        self.assertEqual(layers_value.quantize(Decimal("0.01")), Decimal("51500.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.batch_product), Decimal("51500.00"))

        entry = shipment.journal_entry
        debits = entry.lines.aggregate(total=Sum("debit"))["total"]
        credits = entry.lines.aggregate(total=Sum("credit"))["total"]
        self.assertEqual(debits, credits)
        self.assertEqual(_balances(self.company, "1200"), Decimal("51500.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-1500.00"))

    def test_mixed_shipment_receives_tracked_and_plain_lines(self):
        shipment = self._shipment(
            [
                (self.batch_product, "10", "10", self._batch_line()),
                (self.product, "5", "10"),
            ]
        )

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        batch = ProductBatch.objects.get(product=self.batch_product, batch_number="B-2026-01")
        self.assertEqual(batch.quantity, Decimal("10.000"))
        # البند العادي بلا تشغيلة: رصيد مخزون فقط، ولا تشغيلة تُنسب له.
        self.assertEqual(ProductBatch.objects.filter(product=self.product).count(), 0)
        plain_stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(plain_stock.quantity, Decimal("5.000"))
        self.assertEqual(StockCostLayer.objects.filter(product=self.product).exclude(batch__isnull=True).count(), 0)

    def test_two_batches_of_the_same_product_get_their_own_layers_and_quantities(self):
        shipment = self._shipment(
            [
                (self.batch_product, "30", "10", self._batch_line(batch_number="B-JAN")),
                (
                    self.batch_product,
                    "20",
                    "10",
                    self._batch_line(batch_number="B-FEB", expiry_date=datetime.date(2027, 2, 1)),
                ),
            ]
        )

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        jan = ProductBatch.objects.get(product=self.batch_product, batch_number="B-JAN")
        feb = ProductBatch.objects.get(product=self.batch_product, batch_number="B-FEB")
        self.assertEqual(jan.quantity, Decimal("30.000"))
        self.assertEqual(feb.quantity, Decimal("20.000"))
        self.assertEqual(StockCostLayer.objects.filter(batch=jan).count(), 1)
        self.assertEqual(StockCostLayer.objects.filter(batch=feb).count(), 1)
        # FEFO: الأقدم صلاحية أولًا — B-JAN قبل B-FEB.
        consumed = consume_batch_fifo(
            company=self.company, branch=self.branch, product=self.batch_product, quantity=Decimal("35")
        )
        self.assertEqual([(row.batch_number, quantity) for row, quantity in consumed][0][0], "B-JAN")
        self.assertEqual(sum((quantity for _row, quantity in consumed), Decimal("0")), Decimal("35"))

    # ------------------------------------------------- بيانات ناقصة/خطأ
    def test_expiry_before_production_is_refused(self):
        shipment = self._shipment(
            [
                (
                    self.batch_product,
                    "10",
                    "10",
                    self._batch_line(
                        production_date=datetime.date(2027, 5, 1),
                        expiry_date=datetime.date(2027, 1, 1),
                    ),
                )
            ]
        )

        with self.assertRaisesMessage(ValueError, "قبل تاريخ الإنتاج"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_existing_batch_with_another_expiry_is_refused_with_its_date(self):
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            batch_number="B-2026-01",
            expiry_date=datetime.date(2026, 6, 1),
            quantity=Decimal("0"),
        )
        shipment = self._shipment([(self.batch_product, "10", "10", self._batch_line())])

        with self.assertRaisesMessage(ValueError, "مسجلة بتاريخ صلاحية"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(
            ProductBatch.objects.get(product=self.batch_product, batch_number="B-2026-01").quantity,
            Decimal("0.000"),
        )

    # ---------------------------------------------------------- قواعد التتبع
    def test_expired_batch_is_received_but_cannot_be_sold(self):
        shipment = self._shipment(
            [
                (
                    self.batch_product,
                    "10",
                    "10",
                    self._batch_line(
                        production_date=datetime.date(2024, 1, 1),
                        expiry_date=datetime.date(2025, 1, 1),
                    ),
                )
            ]
        )

        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        batch = ProductBatch.objects.get(product=self.batch_product, batch_number="B-2026-01")
        self.assertEqual(batch.quantity, Decimal("10.000"))
        with self.assertRaisesMessage(ValueError, "منتهية الصلاحية"):
            validate_batch_for_sale(
                batch,
                product=self.batch_product,
                branch=self.branch,
                quantity=Decimal("1"),
                on_date=datetime.date(2026, 12, 22),
            )

    # ---------------------------------------------------------------- العكس
    def test_reversing_the_receipt_empties_the_batch(self):
        shipment = self._shipment([(self.batch_product, "10", "10", self._batch_line())])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="كمية خاطئة")

        batch = ProductBatch.objects.get(product=self.batch_product, batch_number="B-2026-01")
        self.assertEqual(batch.quantity, Decimal("0.000"))
        self.assertEqual(StockCostLayer.objects.filter(product=self.batch_product, quantity__gt=0).count(), 0)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.batch_product)
        self.assertEqual(stock.quantity, Decimal("0.000"))

    def test_reversing_refuses_when_part_of_the_batch_was_sold(self):
        shipment = self._shipment([(self.batch_product, "10", "10", self._batch_line())])
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        batch = ProductBatch.objects.get(product=self.batch_product, batch_number="B-2026-01")
        # صرف ٣ وحدات من التشغيلة يحاكي بيعًا خرج من المخزن.
        batch.quantity = Decimal("7.000")
        batch.save(update_fields=["quantity"])
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.batch_product)
        stock.quantity = Decimal("7.000")
        stock.save(update_fields=["quantity"])

        with self.assertRaises(ValueError):
            reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="اختبار")

        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("7.000"))
