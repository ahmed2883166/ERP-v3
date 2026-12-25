"""M-107 — ردّ خامة مصروفة من أمر شغل.

قبل الإصلاح: الخامة تُصرف مرة واحدة ولا سبيل لردّها من الموديول — لا
كمية ترجع للمخزون ولا قيد يُعكس، فتبقى التكلفة على الأمر وعلى 5000.
بعد الإصلاح: الردّ يعيد الكمية بتكلفة الصرف، ويعكس قيد الصرف (كليًا
بعكس القيد، وجزئيًا بقيد تصحيح 1200/5000)، والفوترة تتبع المتبقي.
"""

from decimal import Decimal

from accounting.models import JournalEntry, JournalLine
from retail.models import Stock, StockMovement

from .tests import ServicesBase


class MaterialReturnTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.product = self.make_product(quantity="10", cost="50", sale="80")
        self.order = self.make_order(amount="500", tax_rate="0")
        self.material = self.add_material(self.order["id"], self.product, quantity="2")
        self.client.post(
            f"/api/services/orders/{self.order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{self.order['id']}/start/", {}, format="json")
        self.client.post(f"/api/services/orders/{self.order['id']}/consume-materials/", {}, format="json")
        self.stock = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse, product=self.product
        )
        self.assertEqual(self.stock.quantity, Decimal("8.000"))

    def _return(self, quantity=None, material=None):
        payload = {"material": (material or self.material)["id"]}
        if quantity is not None:
            payload["quantity"] = quantity
        return self.client.post(f"/api/services/orders/{self.order['id']}/return-material/", payload, format="json")

    def test_full_return_restores_stock_and_reverses_journal(self):
        resp = self._return()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal("10.000"))

        issue = JournalEntry.objects.get(source_type="service_material_issue", reversal_of__isnull=True)
        issue.refresh_from_db()
        self.assertEqual(issue.status, JournalEntry.Status.REVERSED)
        # القيد المعكوس يحمل المبلغ نفسه في الجهة المعاكسة.
        reversal = JournalEntry.objects.get(reversal_of=issue)
        issue_sides = {line.account.code: (line.debit, line.credit) for line in JournalLine.objects.filter(entry=issue)}
        reversal_sides = {
            line.account.code: (line.debit, line.credit) for line in JournalLine.objects.filter(entry=reversal)
        }
        # العكس مرآة قيد الصرف نفسه: نفس الأكواد بالمقلوب — لا رقم حساب
        # مثبَّت هنا، فأي تغيير في حساب الصرف يتبعه العكس تلقائيًا.
        self.assertEqual(set(reversal_sides), set(issue_sides))
        for code, (debit, credit) in issue_sides.items():
            self.assertEqual(reversal_sides[code], (credit, debit), code)
        # الخامة رجعت «غير مصروفة» فلا تدخل الفوترة.
        detail = self.client.get(f"/api/services/orders/{self.order['id']}/")
        self.assertEqual(detail.data["materials_charge"], "0.00")
        self.assertEqual(detail.data["billable_amount"], "500.00")

    def test_partial_return_keeps_remaining_charge_and_posts_correction(self):
        resp = self._return(quantity="1")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal("9.000"))

        correction = JournalEntry.objects.get(source_type="service_material_return")
        debits = {line.account.code: line.debit for line in JournalLine.objects.filter(entry=correction)}
        self.assertEqual(debits.get("1200"), Decimal("50.00"))
        # المتبقي المصروف وحده يُفوتر: 1 × 80 = 80 (بدل 160).
        detail = self.client.get(f"/api/services/orders/{self.order['id']}/")
        self.assertEqual(detail.data["materials_charge"], "80.00")
        self.assertEqual(detail.data["materials_cost"], "50.00")

    def test_returning_more_than_issued_is_refused(self):
        resp = self._return(quantity="3")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_returning_on_invoiced_order_is_refused(self):
        self.client.post(f"/api/services/orders/{self.order['id']}/complete/", {"actual_hours": "2"}, format="json")
        invoice = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [self.order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(invoice.status_code, 201, invoice.content)
        resp = self._return()
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_return_writes_stock_movement_with_service_source(self):
        resp = self._return(quantity="1")
        self.assertEqual(resp.status_code, 200, resp.content)
        movement = StockMovement.objects.get(source_type="service_material_return")
        self.assertEqual(movement.quantity, Decimal("1.000"))
        self.assertEqual(movement.unit_cost, Decimal("50.0000"))
