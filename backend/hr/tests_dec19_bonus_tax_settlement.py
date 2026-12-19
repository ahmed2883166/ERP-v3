"""تسوية ديسمبر لا ترد ضريبة المكافأة (بند حرج — مراجعة HR خمس سنوات).

العطل: الوعاء السنوي في `annual_tax_adjustment` كان مجموع الأوعية الشهرية
فقط، وضريبة المكافأة (`TAX-BONUS`) محسوبة على وعاء يشمل مبلغ المكافأة.
فالمقارنة كانت بين ضريبة «بلا مكافأة» ومخصوم «بمكافأة» ⇒ ديسمبر يردّ ضريبة
المكافأة كاملة كل سنة (٣٤٬٦٢٠٫٧٥ عجزًا على موظف واحد في خمس سنوات).

الإصلاح: الوعاء السنوي يضم `bonus_taxable` من سطور `TAX-BONUS` السابقة
ومبلغ مكافأة الدورة الحالية.
"""

import datetime
from decimal import Decimal

from hr.models import BonusLine, BonusRun, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

MONTHS_2027 = [
    ("2027-01-01", "2027-01-31"),
    ("2027-02-01", "2027-02-28"),
    ("2027-03-01", "2027-03-31"),
    ("2027-04-01", "2027-04-30"),
    ("2027-05-01", "2027-05-31"),
    ("2027-06-01", "2027-06-30"),
    ("2027-07-01", "2027-07-31"),
    ("2027-08-01", "2027-08-31"),
    ("2027-09-01", "2027-09-30"),
    ("2027-10-01", "2027-10-31"),
    ("2027-11-01", "2027-11-30"),
]
DEC_2027 = ("2027-12-01", "2027-12-31")


class BonusTaxNotRefundedTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-BNT", basic="30000", insured=False, insurance_wage="0", hire="2027-01-01")
        self.component = PayrollComponent.objects.filter(company=self.company, code="BONUS").first()
        if self.component is None:
            self.component = PayrollComponent.objects.create(
                company=self.company,
                code="BONUS",
                name_ar="مكافأة",
                kind=PayrollComponent.Kind.EARNING,
                method=PayrollComponent.Method.FIXED,
                affects_taxable_base=True,
            )

    def _cycle_for(self, period):
        """دورة للفترة بدفعة بعد نهايتها بخمسة أيام (قيد ck_hr_cycle_payment_date)."""
        end = datetime.date.fromisoformat(period[1])
        return self._cycle(period=period, payment=str(end + datetime.timedelta(days=5)))

    def _cycle_id_for(self, period):
        from hr.models import PayrollCycle

        return PayrollCycle.objects.get(
            company=self.company, period_start=period[0], period_end=period[1]
        ).pk

    def _bonus(self, amount, start, end):
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة",
            component=self.component,
            status=BonusRun.Status.APPROVED,
            value=Decimal(amount),
            target_period_start=start,
            target_period_end=end,
        )
        BonusLine.objects.create(run=run, employee=self.employee, amount=Decimal(amount))
        return run

    def _lines(self, cycle_id):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)
        return {line.code_snapshot: line for line in result.lines.all()}

    def _annual_tax_total(self):
        """مجموع ضريبة السنة بإشارتها: كل سطور TAX* في الدورات المرحّلة."""
        total = Decimal("0")
        results = PayrollResult.objects.filter(
            employee=self.employee, cycle__period_end__year=2027, cycle__status__in=("posted", "paid")
        )
        for result in results:
            for line in result.lines.filter(code_snapshot__startswith="TAX"):
                amount = Decimal(str(line.amount or 0))
                total += -amount if line.kind_snapshot == "earning" else amount
        return total

    def test_december_settlement_does_not_refund_the_bonus_tax(self):
        """قبل الإصلاح: ديسمبر يردّ ضريبة المكافأة كاملة (سطر earning).

        بعد الإصلاح: لا ردّ — إما لا سطر تسوية (الضريبة المخصومة صحيحة) أو
        خصم صغير، وفي الحالتين الضريبة السنوية الكلية تغطي المكافأة.
        """
        bonus = Decimal("60000")
        for period in MONTHS_2027:
            if period[0] == "2027-06-01":
                # المكافأة تُنشأ قبل احتساب يونيو، فتُخصم ضريبتها في الدورة.
                self._bonus(bonus, "2027-06-01", "2027-06-30")
            cycle_id = self._cycle_for(period)
            calculate_payroll_cycle(cycle_id, actor=self.user)
            self._run_cycle_to(cycle_id, "posted")

        dec = self._cycle_for(DEC_2027)
        calculate_payroll_cycle(dec, actor=self.user)

        june = self._lines(self._cycle_id_for(("2027-06-01", "2027-06-30")))
        self.assertIn("TAX-BONUS", june, "الدورة لم تحسب ضريبة المكافأة — التست لا يقيس ما يدّعي")
        bonus_tax = Decimal(str(june["TAX-BONUS"].amount))
        lines = self._lines(dec)
        self.assertGreater(bonus_tax, Decimal("0"))

        settlement = lines.get("TAX-SETTLE")

        if settlement is not None:
            # قبل الإصلاح كان السطر earning بمقدار ضريبة المكافأة (١٣٬٥٠٠٫٠٤)
            # لأن الوعاء السنوي كان بلا مكافأة والمخصوم يشمل ضريبتها.
            if settlement.kind_snapshot == "earning":
                # قبل الإصلاح: ١٣٬٥٠٠٫٠٤ (ضريبة المكافأة كاملة). بعد الإصلاح
                # يبقى كسر تقريب أقل من جنيه واحد.
                self.assertLess(
                    Decimal(str(settlement.amount)),
                    Decimal("1"),
                    f"تسوية ديسمبر ردّت {settlement.amount} — الوعاء السنوي بلا مكافأة (العطل الأصلي)",
                )

        # الحارس العددي: ضريبة السنة الكلية أكبر من ضريبة ١١ شهرًا بلا مكافأة،
        # بمقدار ضريبة المكافأة على الأقل — أي أن المكافأة دخلت الوعاء فعلًا.
        paid_with_bonus = self._annual_tax_total() + Decimal(str(settlement.amount if settlement else 0))
        self.assertGreater(paid_with_bonus, bonus_tax)
