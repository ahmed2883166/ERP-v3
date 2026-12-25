"""CON-2: غرامة التأخير تُخصم مرة واحدة، والباقي يُسوّى بمستند مستقل.

المصدر: تقرير مراجعة المقاولات (٥ سنوات) — بندان حرجان على main 0b691fc5:
- `late_penalty_for` يحسب الغرامة التراكمية، و`approve_billing` كان يخصمها
  كاملة في كل مستخلص بعد التسليم، ويرفض المستخلص كله إذا تجاوزت قيمته.
- لا دفعة مقدمة على عقود المقاولات ولا استرداد لها، فمقدمة العميل تبقى في
  2140 بلا مسار، وبند خصم على 2140 مرفوض.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from .models import (
    BillingLine,
    Contract,
    ContractPenaltySettlement,
    ProgressBilling,
)
from .services import (
    approve_billing,
    late_penalty_deducted,
    late_penalty_outstanding,
    reverse_late_penalty_settlement,
    settle_late_penalty,
)
from .tests_con1_fixes import ContractingCon1Tests

YEAR = 2026
TODAY = datetime.date(YEAR, 12, 19)
DELIVERY = datetime.date(YEAR, 9, 29)  # ٩١ يومًا بعد ٣٠ يونيو


class _Fixtures:
    def setUp(self):
        # العقد بنسبة محجوز ٠ لأن هذه التستات لا تختبر المحجوز: المستخلص
        # هنا بنسبة ٠ (حارس بند ٦٩ يرفض نسبة أقل من نسبة العقد).
        ContractingCon1Tests.setUp(self)
        self.contract.retention_rate = D("0")
        self.contract.save(update_fields=["retention_rate"])

    def gl(self, code):
        from accounting.services import effective_journal_lines

        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((row.debit - row.credit for row in rows), D("0"))

    def _billing(self, quantity, billing_date, tax_rate=D("0"), retention_rate=D("0")):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=billing_date,
            retention_rate=retention_rate,
            tax_rate=tax_rate,
            created_by=self.user,
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D(quantity), unit_price=D("1000")
        )
        return approve_billing(billing.pk, company=self.company, actor=self.approver)


@override_settings(TEST_TODAY=TODAY)
class LatePenaltyOnceTests(_Fixtures, TestCase):
    """الغرامة التراكمية تُخصم مرة واحدة، لا في كل مستخلص بعد التسليم."""

    def setUp(self):
        super().setUp()
        self.contract.amount = D("200000")
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = DELIVERY
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=[
                "amount",
                "end_date",
                "actual_delivery_date",
                "late_penalty_rate",
                "late_penalty_cap_pct",
            ]
        )

    def test_the_penalty_is_deducted_once_and_not_again_on_the_next_billing(self):
        # ٩١ يومًا × 0.5% × 200,000 = 91,000، والسقف 10% = 20,000.
        first = self._billing("100", datetime.date(YEAR, 10, 5))
        second = self._billing("100", datetime.date(YEAR, 10, 20))
        self.assertEqual(first.late_penalty_amount, D("20000.00"))
        self.assertEqual(second.late_penalty_amount, D("0.00"))
        self.assertEqual(late_penalty_deducted(self.contract), D("20000.00"))
        # الإيراد 100,000 + 100,000 − 20,000 غرامة مرة واحدة.
        self.assertEqual(self.gl("4300"), D("-180000"))
        self.assertEqual(late_penalty_outstanding(self.contract, datetime.date(YEAR, 10, 20))["due"], D("0.00"))

    def test_penalty_beyond_the_billing_does_not_block_the_billing(self):
        self.contract.amount = D("1000000")
        self.contract.save(update_fields=["amount"])
        # السقف 10% من مليون = 100,000 غرامة، والمستخلص 40,000 فقط:
        # تُخصم قيمته كلها ويبقى 60,000 مستحقًا لتسوية أو مستخلص لاحق.
        billing = self._billing("40", datetime.date(YEAR, 12, 1))
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing.late_penalty_amount, D("40000.00"))
        self.assertEqual(billing.amount, D("0.00"))
        self.assertEqual(late_penalty_outstanding(self.contract, datetime.date(YEAR, 12, 1))["due"], D("60000.00"))

    def test_the_excess_penalty_is_settled_by_a_separate_document(self):
        self.contract.amount = D("1000000")
        self.contract.save(update_fields=["amount"])
        self._billing("40", datetime.date(YEAR, 12, 1))
        settlement = settle_late_penalty(
            company=self.company,
            contract=self.contract,
            settlement_date=datetime.date(YEAR, 12, 5),
            user=self.approver,
        )
        # المستخلص خصم 40,000 من الغرامة، فيبقى 60,000 للتسوية.
        self.assertEqual(settlement.amount, D("60000.00"))
        self.assertEqual(settlement.status, ContractPenaltySettlement.Status.POSTED)
        # تخفيض إيراد العقد مقابل رصيد دائن للعميل.
        self.assertEqual(self.gl("4300"), D("60000"))  # إيراد 40,000 − غرامة 40,000 + تسوية 60,000
        self.assertEqual(self.gl("1100"), D("-60000"))  # ذمة العميل 0 − 60,000 تسوية
        # بعد التسوية لا تُخصم الغرامة مرة أخرى من المستخلص التالي.
        second = self._billing("100", datetime.date(YEAR, 12, 10))
        self.assertEqual(second.late_penalty_amount, D("0.00"))
        self.assertEqual(late_penalty_outstanding(self.contract, datetime.date(YEAR, 12, 10))["due"], D("0.00"))

    def test_settlement_is_capped_at_the_outstanding_penalty_and_can_be_reversed(self):
        self.contract.amount = D("1000000")
        self.contract.save(update_fields=["amount"])
        self._billing("40", datetime.date(YEAR, 12, 1))
        with self.assertRaisesMessage(ValueError, "يتجاوز الغرامة المتبقية"):
            settle_late_penalty(
                company=self.company,
                contract=self.contract,
                settlement_date=datetime.date(YEAR, 12, 5),
                amount=D("150000"),
                user=self.approver,
            )
        settlement = settle_late_penalty(
            company=self.company,
            contract=self.contract,
            settlement_date=datetime.date(YEAR, 12, 5),
            user=self.approver,
        )
        reversed_settlement = reverse_late_penalty_settlement(settlement.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_settlement.status, ContractPenaltySettlement.Status.REVERSED)
        self.assertEqual(late_penalty_outstanding(self.contract, datetime.date(YEAR, 12, 6))["due"], D("60000.00"))

    def test_no_penalty_without_an_explicit_rate_on_the_contract(self):
        contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-NO-PENALTY",
            title="عقد بلا غرامة",
            amount=D("100000"),
            retention_rate=D("0"),
            end_date=datetime.date(YEAR, 6, 30),
            actual_delivery_date=DELIVERY,
            status="ACTIVE",
        )
        self.assertEqual(contract.late_penalty_rate, D("0.00"))
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=contract,
            billing_date=datetime.date(YEAR, 10, 5),
            retention_rate=D("0"),
            tax_rate=D("0"),
        )
        BillingLine.objects.create(billing=billing, boq_item=self.boq, executed_quantity=D("50"), unit_price=D("1000"))
        approved = approve_billing(billing.pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.late_penalty_amount, D("0.00"))
        self.assertEqual(approved.amount, D("50000.00"))
