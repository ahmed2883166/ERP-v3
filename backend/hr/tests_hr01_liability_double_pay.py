"""HR-01: صرف صافي دورة المرتبات مرة واحدة فقط.

تسوية التزام الدورة ثم صرفها كانت تُخرج الصافي مرتين من الخزينة
(46,944.54 بدل 23,472.27 في سيناريو المراجعة)، ويصبح 2200 مدينًا.
"""

from decimal import Decimal

from hr.models import PayrollCycle
from hr.services import available_liability_balance
from hr.tests import HrTestBase


def _settle(client, cash, cycle_id, amount):
    return client.post(
        "/api/hr/payroll-liability-settlements/",
        {
            "cycle": cycle_id,
            "treasury_account": cash.pk,
            "amount": str(amount),
            "settlement_date": "2025-02-06",
            "description": "تسوية التزام",
        },
        format="json",
    )


class PayrollLiabilityDoublePayTests(HrTestBase):
    """صرف الدورة لا يُخرج نقدًا أكثر من الصافي المستحق."""

    def _posted_cycle_net(self):
        self._employee(code="E001", basic="30000", insurance_wage="30000")
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        return cycle_id, sum((row.net_pay for row in cycle.results.all()), Decimal("0"))

    def test_settlement_linked_to_posted_unpaid_cycle_is_refused(self):
        """الدورة المرحّلة غير المصروفة تُصرف من شاشتها وحدها.

        حارس التسوية يرفض ربط تسوية التزام بدورة POSTED، فلا يخرج الصافي
        من الخزينة مرتين أصلًا، ويبقى الصرف هو المسار الوحيد.
        """
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = _settle(self.client, self.cash, cycle_id, net)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مرحّلة ولم تُصرف", str(resp.json()))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)
        self.assertEqual(available_liability_balance(self.company), net)
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.POSTED)

    def test_pay_refused_after_unlinked_settlement_consumed_part_of_the_liability(self):
        """تسوية غير مربوطة بدورة تستهلك 2200، فيُرفض الصرف لنقص الالتزام."""
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": "10000",
                "settlement_date": "2025-02-06",
                "description": "تسوية التزام غير مربوطة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(available_liability_balance(self.company), net - Decimal("10000"))
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk, "payment_date": str(PayrollCycle.objects.get(pk=cycle_id).payment_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)

    def test_pay_still_allowed_when_liability_covers_the_net(self):
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        self.assertEqual(available_liability_balance(self.company), net)
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk, "payment_date": str(PayrollCycle.objects.get(pk=cycle_id).payment_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
