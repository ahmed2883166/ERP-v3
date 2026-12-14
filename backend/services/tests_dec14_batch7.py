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
