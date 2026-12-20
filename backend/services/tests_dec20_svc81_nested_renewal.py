"""بند ٨١: تجديد متداخل يفوتر الشهر مرتين.

`renew_contract` كان يسمح ببداية تجديد داخل فترة العقد الحالي: يُقصّ تاريخ
نهاية القديم قبل البدء، لكن دورة الشهر المولّدة في العقد القديم تغطي الشهر
كاملًا — فتُفوتر أيام الفترة المشتركة مرتين (دورة القديم + دورة الجديد).
الحارس يمنع بداية تجديد داخل فترة مولّدة، ويترك التجديد الطبيعي (بعد آخر
دورة) يعمل.
"""

import datetime
from decimal import Decimal

from services.models import ServiceBillingCycle
from services.services import generate_billing_cycle, renew_contract
from services.tests import ServicesBase


class NestedRenewalTests(ServicesBase):
    def _monthly_contract(self, months=3):
        start = self.today.replace(day=1)
        end = (start + datetime.timedelta(days=32 * months)).replace(day=1) - datetime.timedelta(days=1)
        contract = self.make_contract(
            title="اشتراك متداخل",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(start),
            end_date=str(end),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        return contract, start, end

    def test_renewal_starting_inside_a_billed_month_is_refused(self):
        contract, start, _end = self._monthly_contract()
        cycle, created = generate_billing_cycle(contract["id"], period_day=start, actor=self.admin)
        self.assertTrue(created)
        self.assertEqual(cycle.amount, Decimal("3000.00"))

        with self.assertRaisesMessage(ValueError, "مفوتر بالفعل"):
            renew_contract(
                contract["id"],
                start_date=start + datetime.timedelta(days=14),
                actor=self.admin,
            )

        # لا عقد جديد ولا تغيير في نهاية العقد القديم.
        from services.models import ServiceContract

        original = ServiceContract.objects.get(pk=contract["id"])
        self.assertFalse(original.renewals.exists())
        self.assertEqual(original.end_date, _end)

    def test_renewal_after_the_last_billed_cycle_works(self):
        contract, start, _end = self._monthly_contract()
        generate_billing_cycle(contract["id"], period_day=start, actor=self.admin)
        next_month = (start + datetime.timedelta(days=32)).replace(day=1)

        renewed = renew_contract(contract["id"], start_date=next_month, actor=self.admin)

        self.assertEqual(renewed.start_date, next_month)
        self.assertEqual(renewed.renewed_from_id, contract["id"])
        self.assertEqual(
            ServiceBillingCycle.objects.filter(contract_id=contract["id"]).count(),
            1,
        )
