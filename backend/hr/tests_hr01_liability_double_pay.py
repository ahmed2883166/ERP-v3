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
            "settlement_date": "2027-02-06",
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

    def test_pay_refused_after_full_settlement_of_cycle_liability(self):
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        resp = _settle(self.client, self.cash, cycle_id, net)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.POSTED)

    def test_pay_refused_when_settlement_consumed_part_of_the_liability(self):
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        resp = _settle(self.client, self.cash, cycle_id, Decimal("10000"))
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(available_liability_balance(self.company), net - Decimal("10000"))
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)

    def test_pay_still_allowed_when_liability_covers_the_net(self):
        cycle_id, net = self._posted_cycle_net()
        self._fund("100000")
        self.assertEqual(available_liability_balance(self.company), net)
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
