"""تأمينات #1 (١٨ ديسمبر): سداد مستحق الجهة كمستند مستقل بسقف.

قبل الإصلاح: لا مسار لسداد 2110/2210 — التسويات تسدّد صافي الموظفين (2200)
وحده، وسداد الجهة كان حركة خزينة عامة بلا سقف ولا ربط بالحساب.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account
from hr.models import PayrollLiabilitySettlement
from hr.services import payroll_entity_dues, settle_entity_liability
from hr.tests import JAN_2027, HrTestBase


class EntityLiabilitySettlementTests(HrTestBase):
    def _posted_cycle(self):
        self._employee(code="E810", basic="30000", insurance_wage="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        return cycle_id

    def _fund(self):
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=JAN_2027[0],
            description="تمويل",
        )

    def test_dues_show_tax_and_insurance_separately(self):
        self._posted_cycle()
        dues = payroll_entity_dues(self.company)
        self.assertGreater(Decimal(dues["tax"]["due"]), Decimal("0"))
        self.assertGreater(Decimal(dues["insurance"]["due"]), Decimal("0"))
        self.assertEqual(dues["tax"]["account_code"], "2110")
        self.assertEqual(dues["insurance"]["account_code"], "2210")

    def test_pay_insurance_within_cap_posts_to_2210(self):
        self._posted_cycle()
        self._fund()
        due = Decimal(payroll_entity_dues(self.company)["insurance"]["due"])
        settlement = settle_entity_liability(
            company=self.company,
            treasury_account=self.cash,
            liability="insurance",
            amount=due,
            settlement_date=datetime.date(2027, 2, 10),
            created_by=self.user,
        )
        self.assertEqual(settlement.liability_account, get_account(self.company, "2210"))
        self.assertEqual(settlement.cycle, None)
        dues_after = payroll_entity_dues(self.company)
        self.assertEqual(Decimal(dues_after["insurance"]["due"]), Decimal("0"))
        # الضريبة لم تُمسّ.
        self.assertGreater(Decimal(dues_after["tax"]["due"]), Decimal("0"))

    def test_overpayment_refused(self):
        self._posted_cycle()
        self._fund()
        due = Decimal(payroll_entity_dues(self.company)["tax"]["due"])
        with self.assertRaisesMessage(ValidationError, "يتجاوز مستحق"):
            settle_entity_liability(
                company=self.company,
                treasury_account=self.cash,
                liability="tax",
                amount=due + Decimal("100"),
                settlement_date=datetime.date(2027, 2, 10),
                created_by=self.user,
            )
        self.assertEqual(PayrollLiabilitySettlement.objects.filter(cycle__isnull=True).count(), 0)
