"""سيناريو صرف خامات على أمر شغل وردّها — من المخزون للقيد وبالعكس.

السيناريو كامل على شركة تُنشأ داخل التست: استلام طبقتين بتكلفتين مختلفتين،
صرف خامة على أمر شغل، إنجاز الأمر، ثم ردّ الخامة. وفي كل خطوة يُتحقَّق من
الكمية والقيمة الدفترية والطبقات والقيد (مدين = دائن والحسابات الصح).

طريقة التقييم الافتراضية FIFO، فالطبقة الأقدم تُصرف أولًا: ٤ وحدات من
طبقة ٦×٤٠ = ١٦٠ جنيهًا تكلفة الصرف، لا ٤×متوسط ٥٠.

اختباران يقيسان الحساب الذي يخرج منه الردّ: ١٢٤٠ قبل الإنجاز و٥٠٠٠ بعده
(كانا معلَّمين بـexpectedFailure قبل الإصلاح).
"""

from decimal import Decimal
from accounting.models import JournalEntry, JournalLine
from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer, StockMovement

from .models import ServiceWorkOrderMaterial
from .tests import ServicesBase


class OrderMaterialsScenarioTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.product = Product.objects.create(
            company=self.company,
            name="قطعة غيار",
            sku="PART-LAYERS",
            purchase_price=Decimal("40"),
            sale_price=Decimal("80"),
        )
        # طبقتان مختلفتا التكلفة: ٦×٤٠ ثم ٦×٦٠ — رصيد ١٢ وحدة بقيمة ٦٠٠.
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal("6"),
            unit_cost=Decimal("40"),
            source_type="test",
            source_id="LAYER-1",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=Decimal("6"),
            unit_cost=Decimal("60"),
            source_type="test",
            source_id="LAYER-2",
        )
        self.order = self.make_order(amount="500", tax_rate="0")
        self.material = self.add_material(self.order["id"], self.product, quantity="4")

    # ------------------------------------------------------------------ أدوات

    def _stock(self):
        return Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse, product=self.product
        )

    def _layers(self):
        return list(
            StockCostLayer.objects.filter(
                company=self.company, branch=self.branch, warehouse=self.warehouse, product=self.product
            ).order_by("created_at", "id")
        )

    def _layer_state(self):
        """(الكمية المتبقية، القيمة) لكل طبقة — الطبقات هي أساس التقييم."""
        return [(layer.quantity, layer.quantity * layer.unit_cost) for layer in self._layers()]

    def _entry(self, source_type):
        # قيد العكس يحمل نفس نوع المصدر، فالأصل يُقرأ بالحالة لا بالمصدر وحده.
        entry = JournalEntry.objects.get(company=self.company, source_type=source_type, reversal_of__isnull=True)
        lines = list(JournalLine.objects.filter(entry=entry).select_related("account"))
        return entry, lines

    def _sides(self, lines):
        return {(line.account.code, "debit" if line.debit else "credit"): line.debit or line.credit for line in lines}

    def _assert_balanced(self, lines):
        debits = sum((line.debit for line in lines), Decimal("0"))
        credits = sum((line.credit for line in lines), Decimal("0"))
        self.assertEqual(debits, credits, "القيد غير متوازن")
        self.assertGreater(debits, Decimal("0"), "قيد بلا مبلغ")

    def _start_order(self):
        self.client.post(
            f"/api/services/orders/{self.order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        resp = self.client.post(f"/api/services/orders/{self.order['id']}/start/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _consume(self):
        resp = self.client.post(f"/api/services/orders/{self.order['id']}/consume-materials/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _complete(self):
        resp = self.client.post(
            f"/api/services/orders/{self.order['id']}/complete/", {"actual_hours": "2"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _return(self, quantity=None, material=None):
        payload = {"material": (material or self.material)["id"]}
        if quantity is not None:
            payload["quantity"] = quantity
        return self.client.post(f"/api/services/orders/{self.order['id']}/return-material/", payload, format="json")

    def _issue_entry(self, material_id):
        """أحدث قيد صرف لخامة بعينها — الخامة قد تُصرف أكثر من مرة بعد ردّها."""
        entry = (
            JournalEntry.objects.filter(
                company=self.company, source_type="service_material_issue", source_id=str(material_id)
            )
            .order_by("-id")
            .first()
        )
        return entry, list(JournalLine.objects.filter(entry=entry).select_related("account"))

    def _return_then_reissue(self):
        """ردّ الخامة كاملة بعد الإنجاز ثم صرفها تاني على الأمر المنجز.

        إضافة خامة جديدة لأمر منجز ممنوعة، فالصرف بعد الإنجاز يقع على بند
        رجع للمخزون بالردّ ثم صُرف من جديد — وهو نفس مسار إعادة إرسال
        الإنجاز الذي يصرف ما تبقّى.
        """
        self._start_order()
        self._consume()
        self._complete()
        self.assertEqual(self._return().status_code, 200)
        self._consume()
        material = self.order_material()
        self.assertTrue(material.consumed)
        return material

    # ------------------------------------------------------ الخطوة ١: الصرف

    def test_issue_takes_stock_out_at_fifo_cost_and_loads_it_on_the_order(self):
        self._start_order()
        self._consume()

        # الكمية: ١٢ − ٤ = ٨.
        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("8.000"))

        # الطبقات: أقدم طبقة استُهلك منها ٤ فبقي ٢×٤٠، والثانية كما هي ٦×٦٠.
        self.assertEqual(
            self._layer_state(),
            [(Decimal("2.000"), Decimal("80.0000")), (Decimal("6.000"), Decimal("360.0000"))],
        )
        # القيمة الدفترية تتبع الطبقات: ٨٠ + ٣٦٠ = ٤٤٠.
        self.assertEqual(stock.book_value, Decimal("440.00"))

        # حركة المخزون: صرف بأمر شغل، كمية سالبة على مصدر الخامة.
        movement = StockMovement.objects.get(
            company=self.company, source_type="service_work_order_material", source_id=str(self.material["id"])
        )
        self.assertEqual(movement.quantity, Decimal("-4.000"))
        self.assertEqual(movement.kind, StockMovement.Kind.SERVICE_ISSUE)

        # التكلفة على أمر الشغل: FIFO ⇒ ٤×٤٠ = ١٦٠.
        material = self.order_material()
        self.assertTrue(material.consumed)
        self.assertEqual(material.total_cost, Decimal("160.00"))
        self.assertEqual(material.unit_cost, Decimal("40.0000"))

        # القيد: أعمال تحت التنفيذ مدين / مخزون الصنف دائن، متوازن.
        entry, lines = self._entry("service_material_issue")
        self._assert_balanced(lines)
        sides = self._sides(lines)
        self.assertEqual(sides[("1240", "debit")], Decimal("160.00"))
        self.assertEqual(sides[("1200", "credit")], Decimal("160.00"))
        self.assertEqual(material.journal_entry_id, entry.pk)

    # ------------------------------------------------------ الخطوة ٢: الإنجاز

    def test_completion_moves_the_material_cost_from_wip_to_expense(self):
        self._start_order()
        self._consume()
        self._complete()

        entry, lines = self._entry("service_wip_transfer")
        self._assert_balanced(lines)
        sides = self._sides(lines)
        # ١٢٤٠ يُقفل، والتكلفة تنزل على ٥٠٠٠ (أو حساب تكلفة الصنف).
        self.assertEqual(sides[("1240", "credit")], Decimal("160.00"))
        self.assertEqual(sides[("5000", "debit")], Decimal("160.00"))
        self.assertEqual(self._wip_balance(), Decimal("0.00"))

    # ------------------------------------------------------ الخطوة ٣: الردّ

    def test_full_return_before_completion_restores_quantity_and_value(self):
        self._start_order()
        self._consume()
        resp = self._return()
        self.assertEqual(resp.status_code, 200, resp.content)

        stock = self._stock()
        self.assertEqual(stock.quantity, Decimal("12.000"))
        # القيمة تعود لما كانت عليه قبل الصرف: ٦×٤٠ + ٦×٦٠ = ٦٠٠.
        self.assertEqual(stock.book_value, Decimal("600.00"))
        self.assertEqual(
            sum(
                (quantity * unit for quantity, unit in [(l.quantity, l.unit_cost) for l in self._layers()]),
                Decimal("0"),
            ),
            Decimal("600.0000"),
        )

        # الردّ الكامل يعكس قيد الصرف نفسه: نفس الحسابات بالجهة المعاكسة.
        issue, issue_lines = self._entry("service_material_issue")
        issue.refresh_from_db()
        self.assertEqual(issue.status, JournalEntry.Status.REVERSED)
        reversal = JournalEntry.objects.get(company=self.company, reversal_of=issue)
        reversal_lines = list(JournalLine.objects.filter(entry=reversal).select_related("account"))
        self._assert_balanced(reversal_lines)
        for line in issue_lines:
            mirrored = next(row for row in reversal_lines if row.account_id == line.account_id)
            self.assertEqual(mirrored.debit, line.credit)
            self.assertEqual(mirrored.credit, line.debit)

        # البند رجع «غير مصروف» فلا يدخل الفوترة.
        material = self.order_material()
        self.assertFalse(material.consumed)
        self.assertEqual(material.total_cost, Decimal("0.00"))

    def test_partial_return_before_completion_credits_the_account_holding_the_cost(self):
        """الردّ الجزئي قبل الإنجاز يخرج من ١٢٤٠ — services/services.py:742.

        تكلفة الأمر قبل الإنجاز في ١٢٤٠ (أعمال تحت التنفيذ) لا في ٥٠٠٠،
        فردّ جزء من الخامة يخرج من ١٢٤٠ بنفس المنطق الذي أدخلها به.
        """
        self._start_order()
        self._consume()
        resp = self._return(quantity="1")
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertEqual(self._stock().quantity, Decimal("9.000"))
        self.assertEqual(self._stock().book_value, Decimal("480.00"))

        _, lines = self._entry("service_material_return")
        self._assert_balanced(lines)
        sides = self._sides(lines)
        self.assertEqual(sides[("1200", "debit")], Decimal("40.00"))
        self.assertEqual(sides.get(("1240", "credit")), Decimal("40.00"), "الردّ خرج من حساب لا يحمل التكلفة")
        self.assertEqual(self._wip_balance(), Decimal("120.00"))

    def test_full_return_after_completion_leaves_no_cost_on_the_order(self):
        """الردّ الكامل بعد الإنجاز يخرج التكلفة من ٥٠٠٠ — services/services.py:727.

        بعد الإنجاز انتقلت التكلفة من ١٢٤٠ إلى ٥٠٠٠، فالردّ الكامل يرجّع
        الكمية والمخزون ويخرج التكلفة من ٥٠٠٠، ويترك ١٢٤٠ و٥٠٠٠ على صفر.
        """
        self._start_order()
        self._consume()
        self._complete()
        resp = self._return()
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertEqual(self._stock().quantity, Decimal("12.000"))
        self.assertEqual(self._stock().book_value, Decimal("600.00"))
        self.assertEqual(self._wip_balance(), Decimal("0.00"), "١٢٤٠ اترك برصيد بعد ردّ كامل")
        self.assertEqual(self._cogs_balance(), Decimal("0.00"), "تكلفة خامة مرتجعة فضلت في المصروف")

    def test_issue_after_completion_is_charged_to_cost_not_to_wip(self):
        """صرف خامة بعد إنجاز الأمر يُقيَّد على ٥٠٠٠ مباشرة، لا على ١٢٤٠.

        تحويل الإنجاز وقع قبل الصرف فلن يعود إلى ١٢٤٠ ليُقفلها، فتكلفتها
        كانت تبقى هناك بلا مصروف ولا قفل، والمصروف يظهر ناقصًا.
        """
        material = self._return_then_reissue()

        _, lines = self._issue_entry(material.pk)
        self._assert_balanced(lines)
        sides = self._sides(lines)
        self.assertEqual(sides[("1200", "credit")], material.total_cost)
        self.assertEqual(sides.get(("5000", "debit")), material.total_cost, "تكلفة صرف بعد الإنجاز لم تُقيَّد مصروفًا")
        self.assertNotIn(("1240", "debit"), sides, "تكلفة صرف بعد الإنجاز دخلت أعمال تحت التنفيذ")
        self.assertEqual(self._wip_balance(), Decimal("0.00"))
        self.assertEqual(self._cogs_balance(), material.total_cost)

    def test_return_of_material_issued_after_completion_leaves_wip_untouched(self):
        """ردّ خامة صُرفت بعد الإنجاز: المخزون يرجع و٥٠٠٠ ينقص، و١٢٤٠ لا يُمسّ."""
        material = self._return_then_reissue()
        cost = material.total_cost
        self.assertEqual(self._wip_balance(), Decimal("0.00"))
        self.assertEqual(self._cogs_balance(), cost)

        resp = self._return()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock().quantity, Decimal("12.000"))
        self.assertEqual(self._stock().book_value, Decimal("600.00"))
        self.assertEqual(self._wip_balance(), Decimal("0.00"), "١٢٤٠ اتحرك في ردّ خامة لم تدخله")
        self.assertEqual(self._cogs_balance(), Decimal("0.00"))
        self.assertFalse(self.order_material().consumed)

    # --------------------------------------------------------------- مساعدات

    def order_material(self):
        return ServiceWorkOrderMaterial.objects.get(pk=self.material["id"])

    def _balance(self, code):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code)
        debits = sum((row.debit for row in rows), Decimal("0"))
        credits = sum((row.credit for row in rows), Decimal("0"))
        return (debits - credits).quantize(Decimal("0.01"))

    def _wip_balance(self):
        return self._balance("1240")

    def _cogs_balance(self):
        return self._balance("5000")
