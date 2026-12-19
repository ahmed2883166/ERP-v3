"""M-089 — عكس تسوية/جرد مرحّلة بمستند عكسي مرتبط، بدقة الطبقات."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockCostLayer
from retail.services import post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class StockAdjustmentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # مخزن فعلي دائم: `first()` قد ترجع None فتتعامل الاستلامات مع
        # المخزن الافتراضي بينما التست يقرأ صفًا بمخزن لا وجود له.
        self.warehouse = Warehouse.objects.filter(company=self.company, branch=self.branch).first()
        if self.warehouse is None:
            self.warehouse = Warehouse.objects.create(
                company=self.company, branch=self.branch, code="REV-WH1", name="مخزن أول", is_default=True
            )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عكس",
            sku="REV-ADJ-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _adjustment(self, counted, system, number):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            number=number,
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=system,
            counted_quantity=counted,
        )
        return adjustment

    def test_gain_reversal_removes_the_layers_the_document_created(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        adjustment = self._adjustment(Decimal("6"), Decimal("4"), "ADJ-REV-1")
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse)
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("6"),
        )

        reversal = reverse_stock_adjustment(adjustment, user=self.user, reason="تسوية خاطئة")

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.REVERSED)
        self.assertEqual(reversal.reversal_of_id, adjustment.pk)
        self.assertTrue(reversal.number.startswith("ADJ"))
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("4"),
        )
        remaining = StockCostLayer.objects.filter(
            company=self.company,
            product=self.product,
            warehouse=self.warehouse,
            source_type="stock_adjustment",
            # الشجرة الحالية توسم طبقات الزيادة برقم المستند لا بمعرّفه.
            source_id=adjustment.number,
        ).aggregate(total=__import__("django.db.models", fromlist=["Sum"]).Sum("quantity"))["total"]
        self.assertEqual(remaining, Decimal("0"))
        self.assertEqual(JournalEntry.objects.filter(reversal_of=adjustment.journal_entry).count(), 1)

    def test_loss_reversal_restores_the_saved_slices(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        adjustment = self._adjustment(Decimal("3"), Decimal("5"), "ADJ-REV-2")
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse)
        line = adjustment.lines.get()
        self.assertTrue(line.consumed_breakdown)
        before = StockCostLayer.objects.filter(
            company=self.company, product=self.product, warehouse=self.warehouse
        ).values_list("quantity", "unit_cost")

        reverse_stock_adjustment(adjustment, user=self.user, reason="عجز غير صحيح")

        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("5"),
        )
        after = StockCostLayer.objects.filter(
            company=self.company, product=self.product, warehouse=self.warehouse, source_type=""
        ).values_list("quantity", "unit_cost")
        self.assertEqual(set(after), set(before))

    def test_reversal_is_refused_twice_and_without_reason(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        adjustment = self._adjustment(Decimal("2"), Decimal("1"), "ADJ-REV-3")
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse)
        with self.assertRaisesMessage(ValueError, "سبب عكس التسوية مطلوب"):
            reverse_stock_adjustment(adjustment, user=self.user, reason="  ")
        reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح")
        with self.assertRaisesMessage(ValueError, "معكوسة بالفعل"):
            reverse_stock_adjustment(adjustment, user=self.user, reason="مرة ثانية")

    def test_gain_reversal_is_refused_when_the_layer_was_consumed_later(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        adjustment = self._adjustment(Decimal("4"), Decimal("2"), "ADJ-REV-4")
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse)
        from retail.costing import consume_stock

        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        # الطبقات ما زالت كافية (٢ مستلمة + ٢ زيادة − ١ مصروفة = ٣) — العكس يمر
        # ويسحب من طبقة الزيادة الموسومة بالمستند لا من الأصلية.
        # الرصيد بعد العكس = ١: عكس زيادة (٢) يلزمه نقص الرصيد بمقدارها، وإلا
        # بقي الرصيد ٣ بلا طبقة تكلفة تقابله وانفصل 1200 عن المخزون. التوقّع
        # القديم (٣) كان يثبت أن عكس الزيادة بلا أثر على الكمية — وهو غلط.
        reversal = reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح بعد صرف")
        self.assertEqual(reversal.reversal_of_id, adjustment.pk)
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("1"),
        )

    def test_branch_level_loss_records_slices_and_reverses_across_warehouses(self):
        second = Warehouse.objects.create(company=self.company, branch=self.branch, code="REV-WH2", name="مخزن ثانٍ")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("120"),
            warehouse=second,
            created_by=self.user,
        )
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.COUNT,
            number="ADJ-REV-5",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, product=self.product, system_quantity=Decimal("5"), counted_quantity=Decimal("1")
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        line = adjustment.lines.get()
        self.assertEqual(len(line.consumed_breakdown), 2)
        self.assertEqual(sum(Decimal(chunk["quantity"]) for chunk in line.consumed_breakdown), Decimal("4"))

        reverse_stock_adjustment(adjustment, user=self.user, reason="جرد خاطئ")

        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("2"),
        )
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=second).quantity, Decimal("3")
        )

    def test_reversal_only_takes_layers_tagged_with_its_own_document(self):
        """كان بيقيس: رقم مستند مكرر لا يسمح للعكس بسحب طبقات مستند آخر.

        بقى بيقيس: (أ) قاعدة البيانات تمنع تكرار الرقم أصلًا — فالحالة القديمة
        لم تعد ممكنة؛ (ب) عكس مستند لا يسحب إلا الطبقات الموسومة بمعرّفه،
        فطبقات مستند ثانٍ تبقى كما هي.
        """
        from django.db import IntegrityError, transaction

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        first = self._adjustment(Decimal("3"), Decimal("2"), "ADJ-DUP-1")
        post_stock_adjustment(first, created_by=self.user, warehouse=self.warehouse)
        second = self._adjustment(Decimal("5"), Decimal("3"), "ADJ-DUP-2")
        post_stock_adjustment(second, created_by=self.user, warehouse=self.warehouse)

        # (أ) الرقم المكرر مرفوض على مستوى القاعدة.
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._adjustment(Decimal("6"), Decimal("5"), "ADJ-DUP-1")

        reverse_stock_adjustment(first, user=self.user, reason="عكس الأول")

        # (ب) طبقة المستند الثاني (٢) باقية، وطبقة الأول (١) اختفت.
        remaining = StockCostLayer.objects.filter(
            company=self.company, product=self.product, warehouse=self.warehouse, source_type="stock_adjustment"
        )
        self.assertEqual(sum((layer.quantity for layer in remaining), Decimal("0")), Decimal("2"))
        # عكس زيادة المستند الأول ينقص المخزون بمقداره (١): ٥ ← ٤ — القرار
        # المحاسبي أن عكس الزيادة يلزمه نقص الرصيد، وإلا انفصل 1200 عن المخزون.
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("4"),
        )

    def test_two_lines_of_the_same_product_in_two_warehouses_reverse_their_own_layers(self):
        second = Warehouse.objects.create(company=self.company, branch=self.branch, code="REV-WH3", name="مخزن ثالث")
        for warehouse, qty in ((self.warehouse, Decimal("2")), (second, Decimal("3"))):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=qty,
                unit_cost=Decimal("100"),
                warehouse=warehouse,
                created_by=self.user,
            )
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            number="ADJ-REV-6",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        for warehouse, counted in ((self.warehouse, Decimal("4")), (second, Decimal("5"))):
            StockAdjustmentLine.objects.create(
                adjustment=adjustment,
                product=self.product,
                warehouse=warehouse,
                system_quantity=Decimal("2") if warehouse is self.warehouse else Decimal("3"),
                counted_quantity=counted,
            )
        # بند لكل مخزن: لا مخزن صريح على المستند — كل بند يُطبَّق في مخزنه.
        post_stock_adjustment(adjustment, created_by=self.user)
        self.assertEqual(StockAdjustmentLine.objects.filter(adjustment=adjustment, warehouse=self.warehouse).count(), 1)
        self.assertEqual(StockAdjustmentLine.objects.filter(adjustment=adjustment, warehouse=second).count(), 1)
        reverse_stock_adjustment(adjustment, user=self.user, reason="تصحيح")

        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("2"),
        )
        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=second).quantity, Decimal("3")
        )

    def test_historical_line_without_warehouse_falls_back_to_source_only(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        adjustment = self._adjustment(Decimal("4"), Decimal("2"), "ADJ-REV-OLD")
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse)
        # محاكاة سجل قديم: البند بلا مخزن، والطبقة موسومة برقم المستند.
        StockAdjustmentLine.objects.filter(adjustment=adjustment).update(warehouse=None)
        StockCostLayer.objects.filter(source_type="stock_adjustment").update(source_id=adjustment.number)

        reverse_stock_adjustment(adjustment, user=self.user, reason="عكس سجل قديم")

        self.assertEqual(
            Stock.objects.get(company=self.company, product=self.product, warehouse=self.warehouse).quantity,
            Decimal("2"),
        )
