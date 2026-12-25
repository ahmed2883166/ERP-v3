"""M-101 — أعمال تحت التنفيذ (1240).

قبل الإصلاح: خامة تُصرف لأمر شغل غير منجز تروح 5000 فورًا، فتُحمَّل قائمة
الدخل تكلفة عمل لم يُسلَّم، وإيراده في شهر لاحق.
بعد الإصلاح: الصرف على 1240 (أصل متداول)، وعند الإنجاز قيد واحد ينقلها
إلى 5000، وإعادة الفتح تُرجعها إلى 1240. وتقرير الخدمة يفصل رصيد 1240.
"""

from decimal import Decimal

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account

from .models import ServiceOrder
from .tests import ServicesBase


def _gl(company, code):
    account = get_account(company, code)
    total = Decimal("0")
    for line in JournalLine.objects.filter(entry__company=company, account=account):
        if line.entry.status == JournalEntry.Status.REVERSED:
            continue
        total += line.debit - line.credit
    return total.quantize(Decimal("0.01"))


class WipMaterialTests(ServicesBase):
    def _issue_material(self):
        product = self.make_product(quantity="10", cost="50", sale="80")
        order = self.make_order(amount="500", tax_rate="0")
        self.add_material(order["id"], product, quantity="2")
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        resp = self.client.post(f"/api/services/orders/{order['id']}/consume-materials/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return order

    def _gl(self, code):
        return _gl(self.company, code)

    def test_material_issue_goes_to_wip_not_expense(self):
        self._issue_material()
        self.assertEqual(_gl(self.company, "1240"), Decimal("100.00"))
        self.assertEqual(_gl(self.company, "5000"), Decimal("0.00"))

    def test_completion_transfers_wip_to_cost(self):
        order = self._issue_material()
        resp = self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_gl(self.company, "1240"), Decimal("0.00"))
        self.assertEqual(_gl(self.company, "5000"), Decimal("100.00"))
        transfer = JournalEntry.objects.get(source_type="service_wip_transfer", source_id=str(order["id"]))
        self.assertIn("أعمال تحت التنفيذ", transfer.description)

    def test_reopen_returns_cost_to_wip(self):
        order = self._issue_material()
        self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        resp = self.client.post(f"/api/services/orders/{order['id']}/reopen/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_gl(self.company, "1240"), Decimal("100.00"))
        self.assertEqual(_gl(self.company, "5000"), Decimal("0.00"))

    def test_report_separates_wip_balance(self):
        order = self._issue_material()
        report = self.client.get("/api/services/reports/")
        self.assertEqual(report.status_code, 200, report.content)
        wip = report.data["wip"]
        self.assertEqual(wip["account_code"], "1240")
        self.assertEqual(Decimal(wip["total"]), Decimal("100.00"))
        self.assertEqual([row["id"] for row in wip["orders"]], [order["id"]])

        # بعد الإنجاز يخرج من أعمال تحت التنفيذ ويدخل التكلفة.
        self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "2"}, format="json")
        report = self.client.get("/api/services/reports/")
        self.assertEqual(Decimal(report.data["wip"]["total"]), Decimal("0.00"))

    def test_cancelled_order_cannot_hold_wip(self):
        """الأمر لا يُلغى بعد صرف خامة — فلا يبقى رصيد عالق في 1240."""
        order = self._issue_material()
        resp = self.client.post(f"/api/services/orders/{order['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(_gl(self.company, "1240"), Decimal("100.00"))
        self.assertEqual(ServiceOrder.objects.get(pk=order["id"]).status, ServiceOrder.Status.IN_PROGRESS)


class WipDataMigrationTests(ServicesBase):
    """هجرة البيانات: رصيد الأوامر المفتوحة القديم ينتقل من 5000 إلى 1240."""

    def test_reclass_moves_legacy_open_order_cost_and_is_idempotent(self):
        from decimal import Decimal
        from importlib import import_module

        from accounting.models import JournalEntry as JE
        from accounting.services import post_journal
        from django.apps import apps as django_apps

        product = self.make_product(quantity="10", cost="50", sale="80")
        order = self.make_order(amount="500", tax_rate="0")
        self.add_material(order["id"], product, quantity="2")
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        self.client.post(f"/api/services/orders/{order['id']}/consume-materials/", {}, format="json")
        # محاكاة الحالة القديمة: قيد الصرف الجديد (1240) يُستبعد، ويُرحّل
        # مكانه قيد «قاعدة قديمة» على 5000 كما كان قبل البند.
        from .models import ServiceWorkOrderMaterial

        material_id = ServiceWorkOrderMaterial.objects.get(order_id=order["id"]).pk
        JE.objects.filter(
            company=self.company, source_type="service_material_issue", source_id=str(material_id)
        ).update(status=JE.Status.REVERSED)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="صرف خامة (قاعدة قديمة)",
            lines=[
                {"account": get_account(self.company, "5000"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1200"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            source_type="service_material_issue",
            source_id="legacy",
        )
        JE.objects.filter(company=self.company, source_type="service_material_issue", source_id="legacy").update(
            status=JE.Status.DRAFT
        )

        migration = import_module("services.migrations.0006_service_wip_reclass")
        migration._reclassify_open_orders(django_apps, None)
        self.assertEqual(_gl(self.company, "1240"), Decimal("100.00"))
        self.assertEqual(_gl(self.company, "5000"), Decimal("0.00"))

        # تشغيلها مرة ثانية لا يرحّل قيدًا ثانيًا.
        migration._reclassify_open_orders(django_apps, None)
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="service_wip_reclass").count(), 1
        )
