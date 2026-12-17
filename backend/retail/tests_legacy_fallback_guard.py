"""قاعدة السقوط على سعر الشراء: بمقدار الرصيد القديم بلا طبقات فقط.

الرصيد القديم = كمية المخزون الفعلية − مجموع كميات طبقات نفس (المخزن،
الصنف). في مساري الحركة:
- الصرف FIFO (_consume_detail)
- الصرف بتكلفة محددة (consume_stock_at_cost)
يُصرَف الجزء غير المغطى بالطبقات بسعر الشراء ما دام في حدود الرصيد
القديم؛ وما زاد على الطبقات + القديم يُرفض برسالة تذكر الطبقات والقديم
والمطلوب.

مساري القراءة (التقييم stock_value/stock_values_for_rows وتخفيض NRV
apply_nrv_write_down) يبقيان على السلوك الموثّق: الجزء غير المغطى
يُقيَّم بسعر الشراء، لأن اختبارات الريبو تفرض ذلك (StockValueLegacyTests،
NrvReversalWithLegacyBalanceTests).
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from audit.models import AuditLog
from retail.costing import (
    apply_nrv_write_down,
    consume_stock,
    consume_stock_at_cost,
    stock_value,
    stock_values_for_rows,
)
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse


class LegacyFallbackGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="LG1", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف قديم",
            sku="LG-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.warehouse.refresh_from_db()

    def _stock(self, quantity="10"):
        return Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal(quantity),
        )

    def _layer(self, quantity, unit_cost="100"):
        return StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id="lg-seed",
        )

    def _mixed(self):
        """١٠٠ وحدة: ٦٠ بطبقات بتكلفة ١٠٠ + ٤٠ قديمة بلا طبقات بسعر شراء ٥٠."""
        self._stock("100")
        self._layer("60", "100")

    def _on_hand(self):
        return Stock.objects.get(branch=self.branch, warehouse=self.warehouse, product=self.product).quantity

    def _layer_qty(self):
        return sum(
            StockCostLayer.objects.filter(
                branch=self.branch, warehouse=self.warehouse, product=self.product
            ).values_list("quantity", flat=True),
            Decimal("0"),
        )

    # ١) الصرف FIFO
    def test_issue_allowed_when_no_layers_at_all(self):
        self._stock()
        total = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
        )
        self.assertEqual(total, Decimal("150.00"))

    def test_issue_takes_legacy_portion_at_purchase_price(self):
        """٦٠ طبقة + ٢٠ من الرصيد القديم لطلب ٨٠ — مسموح."""
        self._mixed()
        total = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            warehouse=self.warehouse,
        )
        # ٦٠ × ١٠٠ + ٢٠ × ٥٠ = ٧٠٠٠
        self.assertEqual(total, Decimal("7000.00"))
        self.assertEqual(self._on_hand(), Decimal("20"))
        self.assertEqual(self._layer_qty(), Decimal("0"))

    def test_issue_rejected_when_request_exceeds_layers_and_legacy(self):
        """٦٠ طبقة ورصيد ٦٠ (مفيش قديم) وطلب ٨٠ — يُرفض."""
        self._stock("60")
        self._layer("60", "100")
        with self.assertRaisesMessage(ValueError, "غير كافية") as ctx:
            consume_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("80"),
                warehouse=self.warehouse,
            )
        message = str(ctx.exception)
        self.assertIn("الطبقات 60", message)
        self.assertIn("رصيد قديم بلا طبقات 0", message)
        self.assertIn("المطلوب 80", message)
        self.assertEqual(self._on_hand(), Decimal("60"))
        self.assertEqual(self._layer_qty(), Decimal("60"))

    # ٢) الصرف بتكلفة محددة
    def test_cost_issue_allowed_when_no_layers_at_all(self):
        self._stock()
        total = consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            warehouse=self.warehouse,
        )
        self.assertEqual(total, Decimal("100.00"))

    def test_cost_issue_takes_legacy_portion_at_purchase_price(self):
        """نفس قاعدة الرصيد القديم على مسار الصرف بتكلفة محددة."""
        self._mixed()
        total = consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("87.5"),
            warehouse=self.warehouse,
        )
        self.assertEqual(total, Decimal("7000.00"))
        self.assertEqual(self._on_hand(), Decimal("20"))
        self.assertEqual(self._layer_qty(), Decimal("0"))

    def test_cost_issue_posts_difference_to_5100(self):
        """صرف ٨٠ بتكلفة ١٠٠ ورصيد فعلي ٧٠٠٠: يعدّي، والفرق ١٠٠٠ على ٥١٠٠ بقيد متوازن."""
        self._mixed()
        total = consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
        )
        self.assertEqual(total, Decimal("8000.00"))
        self.assertEqual(self._on_hand(), Decimal("20"))
        self.assertEqual(self._layer_qty(), Decimal("0"))
        entries = JournalEntry.objects.filter(source_type="stock_cost_variance")
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        self.assertEqual(entry.total_debit, Decimal("1000.00"))
        self.assertEqual(entry.total_credit, Decimal("1000.00"))
        by_code = {line.account.code: line for line in entry.lines.all()}
        self.assertEqual(by_code["1200"].debit, Decimal("1000.00"))
        self.assertEqual(by_code["5100"].credit, Decimal("1000.00"))
        warning = AuditLog.objects.get(action=AuditLog.Action.WARN, resource_type="stock_cost_variance")
        self.assertEqual(warning.details["cost_variance"], "1000.00")
        self.assertEqual(warning.branch, self.branch)

    def test_cost_issue_no_variance_line_when_cost_matches_stock_value(self):
        """فرق صفر: مفيش سطر ٥١٠٠ ولا تحذير."""
        self._mixed()
        consume_stock_at_cost(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("80"),
            unit_cost=Decimal("87.5"),
            warehouse=self.warehouse,
        )
        self.assertFalse(JournalEntry.objects.filter(source_type="stock_cost_variance").exists())
        self.assertFalse(
            AuditLog.objects.filter(action=AuditLog.Action.WARN, resource_type="stock_cost_variance").exists()
        )

    def test_cost_issue_rejected_when_request_exceeds_layers_and_legacy(self):
        self._stock("60")
        self._layer("60", "100")
        with self.assertRaisesMessage(ValueError, "غير كافية"):
            consume_stock_at_cost(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("80"),
                unit_cost=Decimal("100"),
                warehouse=self.warehouse,
            )
        self.assertEqual(self._on_hand(), Decimal("60"))

    # ٣) التقييم — السلوك الموثّق كما هو
    def test_valuation_allowed_when_no_layers_at_all(self):
        self._stock()
        self.assertEqual(
            stock_value(self.company, self.branch, self.product, warehouse=self.warehouse), Decimal("500.00")
        )

    def test_valuation_mixed_stock_keeps_purchase_price_for_uncovered_part(self):
        self._mixed()
        # ٦٠ × ١٠٠ + ٤٠ × ٥٠ = ٨٠٠٠
        self.assertEqual(
            stock_value(self.company, self.branch, self.product, warehouse=self.warehouse),
            Decimal("8000.00"),
        )
        rows = list(Stock.objects.filter(branch=self.branch, product=self.product))
        values = stock_values_for_rows(company=self.company, stocks=rows)
        self.assertEqual(sum(values.values(), Decimal("0")), Decimal("8000.00"))

    # ٤) تخفيض NRV — السلوك الموثّق كما هو
    def test_nrv_allowed_when_no_layers_at_all(self):
        self._stock()
        result = apply_nrv_write_down(
            company=self.company,
            branch=self.branch,
            product=self.product,
            nrv_per_unit=Decimal("30"),
            warehouse=self.warehouse,
            source_id="nrv-legacy",
        )
        self.assertGreater(result["adjustment_amount"], Decimal("0"))

    def test_nrv_mixed_stock_still_writes_down(self):
        self._mixed()
        result = apply_nrv_write_down(
            company=self.company,
            branch=self.branch,
            product=self.product,
            nrv_per_unit=Decimal("30"),
            warehouse=self.warehouse,
            source_id="nrv-legacy-2",
        )
        self.assertGreater(result["adjustment_amount"], Decimal("0"))
