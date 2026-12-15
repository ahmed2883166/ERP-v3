"""دفعة 14 ديسمبر — 7 (خدمات): ضريبة أجرة الساعات بنسبة أمر الشغل.

العيب (41): في دورة الفوترة الشهرية كانت أجرة الساعات تُفوتر بضريبة
العقد لا بضريبة أمر الشغل — أمر بنسبة 7% داخل عقد 14% يخرج بضريبة
العقد (400 × 14% = 56 بدل 28: فرق 28).
"""

from decimal import Decimal

from services.models import ServiceBillingCycle
from services.tests import ServicesBase


class CycleHourlyTaxRateTests(ServicesBase):
    def test_hourly_line_uses_order_tax_rate_not_contract_rate(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            hourly_rate="100",
            tax_rate="14",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        order = self.make_order(
            contract=contract["id"],
            customer=None,
            branch=None,
            amount="0",
            tax_rate="7",
        )
        self.run_order_to_done(order["id"], actual_hours="4")

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle = ServiceBillingCycle.objects.get(pk=resp.data["id"])
        invoice = cycle.sales_invoice
        self.assertIsNotNone(invoice)
        hourly = [line for line in invoice.lines.all() if line.description.startswith("أجرة ساعات")]
        self.assertEqual(len(hourly), 1, [line.description for line in invoice.lines.all()])
        # 4 ساعات × 100 = 400 بضريبة 7% = 28 (لا 56).
        self.assertEqual(hourly[0].tax_rate, Decimal("7.00"))
        self.assertEqual(hourly[0].line_total, Decimal("400.00"))
        # 3000 اشتراك × 14% = 420، + 400 ساعات × 7% = 28 → 448.
        self.assertEqual(invoice.tax_total, Decimal("448.00"))
        self.assertEqual(invoice.subtotal, Decimal("3400.00"))
        self.assertEqual(invoice.total, Decimal("3848.00"))


class ContractFrozenAfterBillingTests(ServicesBase):
    """45: عقد بعد أول دورة فوترة كان يُعدَّل سعره/عميله/فرعه (1000 → 9999)."""

    def setUp(self):
        super().setUp()
        self.contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(self.contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{self.contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _patch(self, payload):
        return self.client.patch(f"/api/services/contracts/{self.contract['id']}/", payload, format="json")

    def test_price_cannot_change_after_first_cycle(self):
        resp = self._patch({"price": "9999"})
        self.assertEqual(resp.status_code, 400, resp.content)
        from services.models import ServiceContract

        self.assertEqual(ServiceContract.objects.get(pk=self.contract["id"]).price, Decimal("1000.00"))

    def test_customer_and_branch_cannot_change_after_first_cycle(self):
        from partners.models import Customer

        other = Customer.objects.create(company=self.company, name="عميل آخر")
        resp = self._patch({"customer": other.pk})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_descriptive_fields_still_editable(self):
        resp = self._patch({"title": "اشتراك صيانة شهري (معدّل)", "notes": "ملاحظة"})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_draft_contract_price_editable(self):
        draft = self.make_contract(title="عقد جديد", price="1000")
        resp = self.client.patch(f"/api/services/contracts/{draft['id']}/", {"price": "2500"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)


class ContractPriceFirstCycleTests(ServicesBase):
    def test_active_contract_price_is_editable_until_first_cycle(self):
        from services.models import ServiceContract

        contract = self.make_contract(
            title="اشتراك قابل لتعديل السعر قبل الفوترة",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        url = f"/api/services/contracts/{contract['id']}/"
        changed = self.client.patch(url, {"price": "2500"}, format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        cycle = self.client.post(f"{url}generate-cycle/", {"period": str(self.today)}, format="json")
        self.assertEqual(cycle.status_code, 201, cycle.content)
        rejected = self.client.patch(url, {"price": "3000"}, format="json")
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertIn("لا يمكن تعديل قيم العقد المالية", rejected.data["non_field_errors"][0])
        self.assertEqual(ServiceContract.objects.get(pk=contract["id"]).price, Decimal("2500.00"))
