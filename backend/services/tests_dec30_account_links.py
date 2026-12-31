"""٣٠ ديسمبر — حسابات أوامر الخدمة من حساب الصنف بدل ١٢٠٠/٥٠٠٠ المحفورين.

العيب (تقرير مراجعة ٢٩/١٢، الصف ١٢): `services.services` كان يحمل:
  - ١٢٠٠ في صرف الخامة وردّها — فخامة في فئة بحساب مخزون مخصص تخرج من
    الجذر ولا ينقص حسابها المخصص.
  - ٥٠٠٠ في نقل تكلفة الخامات عند الإنجاز/إعادة الفتح وفي ردّ الخامة —
    فتجميع تكلفة أصناف مختلفة على ٥٠٠٠ الجذر يخفي تكلفة كل صنف.

القاعدة: حساب الصنف (منتج ← فئة ← ١٢٠٠/٥٠٠٠) عبر `ProductAccountResolver`.
"""

from decimal import Decimal

from accounting.models import ChartOfAccount, JournalEntry

from .tests import ServicesBase


class ServiceOrderAccountLinkTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.custom_inventory = ChartOfAccount.objects.create(
            company=self.company,
            code="1292",
            name_ar="مخزون قطع غيار",
            kind=ChartOfAccount.Kind.ASSET,
        )
        self.custom_cogs = ChartOfAccount.objects.create(
            company=self.company,
            code="5007",
            name_ar="تكلفة قطع غيار",
            kind=ChartOfAccount.Kind.EXPENSE,
        )

    def _order_with_material(self, sku="PART-LINK"):
        product = self.make_product(sku=sku, quantity="10", cost="50", sale="80")
        product.inventory_account = self.custom_inventory
        product.cogs_account = self.custom_cogs
        product.save(update_fields=["inventory_account", "cogs_account"])
        order = self.make_order(amount="500", tax_rate="0")
        material = self.add_material(order["id"], product, quantity="2")
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        return order, material

    def _consume(self, order):
        resp = self.client.post(f"/api/services/orders/{order['id']}/consume-materials/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def _lines(self, source_type, source_id):
        entry = JournalEntry.objects.get(source_type=source_type, source_id=str(source_id))
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}

    def test_material_issue_credits_the_product_inventory_account(self):
        order, material = self._order_with_material()

        self._consume(order)

        lines = self._lines("service_material_issue", material["id"])
        self.assertEqual(lines.get("1240"), (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines.get("1292"), (Decimal("0.00"), Decimal("100.00")))
        self.assertNotIn("1200", lines)

    def test_completion_moves_wip_to_the_product_cogs_account(self):
        order, _material = self._order_with_material()
        self._consume(order)

        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        lines = self._lines("service_wip_transfer", order["id"])
        self.assertEqual(lines.get("5007"), (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines.get("1240"), (Decimal("0.00"), Decimal("100.00")))
        self.assertNotIn("5000", lines)

    def test_partial_material_return_uses_the_product_accounts(self):
        order, material = self._order_with_material()
        self._consume(order)

        resp = self.client.post(
            f"/api/services/orders/{order['id']}/return-material/",
            {"material": material["id"], "quantity": "1"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        lines = self._lines("service_material_return", material["id"])
        # الردّ قبل الإنجاز يخرج من الحساب الذي يحمل التكلفة فعلًا (١٢٤٠)، لا
        # من حساب تكلفة الصنف: الإنجاز لم يقع بعد فلم تصل التكلفة إلى ٥٠٠٧،
        # وكان ردّها منه يترك ١٢٤٠ محمّلًا بتكلفة خامة رجعت للمخزن.
        self.assertEqual(lines.get("1292"), (Decimal("50.00"), Decimal("0.00")))
        self.assertEqual(lines.get("1240"), (Decimal("0.00"), Decimal("50.00")))
        self.assertNotIn("1200", lines)
        self.assertNotIn("5000", lines)

    def test_without_product_mapping_the_standard_codes_stay(self):
        product = self.make_product(sku="PART-PLAIN", quantity="10", cost="50", sale="80")
        order = self.make_order(amount="500", tax_rate="0")
        material = self.add_material(order["id"], product, quantity="2")
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        self._consume(order)

        lines = self._lines("service_material_issue", material["id"])
        self.assertEqual(lines.get("1200"), (Decimal("0.00"), Decimal("100.00")))

        self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        transfer = self._lines("service_wip_transfer", order["id"])
        self.assertEqual(transfer.get("5000"), (Decimal("100.00"), Decimal("0.00")))
