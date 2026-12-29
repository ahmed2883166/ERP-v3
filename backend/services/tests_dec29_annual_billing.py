"""هـ٦ — فوترة سنوية لعقد خدمة.

الاشتراك السنوي يُفوتر مرة كل سنة بقيمة العقد السنوية على فترة سنة كاملة
من تاريخ البدء (ذكرى العقد)، والأيام الأقل من سنة تُفوتر بالتناسب. التكرار
محمي: توليد ثانٍ لنفس الفترة يعيد الدورة القائمة بلا فاتورة ثانية.
"""

import datetime
from decimal import Decimal

from services.models import ServiceBillingCycle, ServiceContract
from services.services import activate_contract, generate_billing_cycle, generate_due_invoices
from services.tests import ServicesBase


class AnnualBillingTests(ServicesBase):
    def _annual_contract(self, *, price="12000", days=364, start=None):
        start = start or (self.today - datetime.timedelta(days=60))
        end = start + datetime.timedelta(days=days)
        contract = self.make_contract(
            title="اشتراك سنوي",
            billing_mode="ANNUAL",
            price=price,
            start_date=str(start),
            end_date=str(end),
        )
        activate_contract(contract["id"], actor=self.admin)
        return contract, start, end

    def test_full_year_cycle_bills_annual_price_once(self):
        contract, start, end = self._annual_contract()
        cycle, created = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        self.assertTrue(created)
        self.assertEqual(cycle.period_start, start)
        self.assertEqual(cycle.period_end, end)
        self.assertEqual(cycle.amount, Decimal("12000.00"))
        self.assertIn("سنوي", cycle.sales_invoice.lines.first().description)

    def test_repeat_generation_does_not_bill_twice(self):
        contract, _start, _end = self._annual_contract()
        first, created = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        second, created_again = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(ServiceBillingCycle.objects.filter(contract_id=contract["id"]).count(), 1)

    def test_short_contract_is_prorated(self):
        # عقد ٦ أشهر داخل سنة: يُفوتر بنسبة أيامه من السنة لا بالقيمة الكاملة.
        contract, start, end = self._annual_contract(days=181)
        cycle, _created = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        days = (end - start).days + 1
        expected = (Decimal("12000") * days / Decimal("365")).quantize(Decimal("0.01"))
        self.assertEqual(cycle.amount, expected)
        self.assertLess(cycle.amount, Decimal("12000"))

    def test_monthly_contract_still_bills_monthly(self):
        start = self.today.replace(day=1)
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(start),
            end_date=str(start + datetime.timedelta(days=200)),
            billing_day=1,
        )
        activate_contract(contract["id"], actor=self.admin)
        cycle, _created = generate_billing_cycle(contract["id"], period_day=start, actor=self.admin)
        self.assertEqual(cycle.amount, Decimal("3000.00"))
        self.assertEqual(
            cycle.period_end, (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        )

    def test_annual_activation_requires_price_and_start(self):
        contract = self.make_contract(
            title="سنوي بلا سعر", billing_mode="ANNUAL", price="0", start_date=str(self.today)
        )
        with self.assertRaisesMessage(ValueError, "سنوية"):
            activate_contract(contract["id"], actor=self.admin)

    def test_bulk_generation_includes_annual_contracts(self):
        contract, _start, _end = self._annual_contract()
        generate_due_invoices(company=self.company, as_of=self.today, actor=self.admin)
        self.assertTrue(ServiceBillingCycle.objects.filter(contract_id=contract["id"]).exists())
        self.assertEqual(ServiceContract.objects.get(pk=contract["id"]).billing_mode, "ANNUAL")
