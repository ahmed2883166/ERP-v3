"""مطابقة ٢٠ ديسمبر (قسم أ — HR): بنود ١٧، ١، ٢، ٧، ٨.

١٧ حرج/جديد: استقطاع المرضية (SICK-DED) بلا حساب مستحقات يرفض ترحيل الدورة
   كلها بسبب يوم مرضية واحد.
١ حرج/جزئي: تسوية ديسمبر تخصم ضريبة مكافأة الدورة نفسها مرتين.
٢ عالٍ/باقي: نافذة المكافأة التراكمية سنة مالية والتسوية سنة ميلادية.
٧ عالٍ/جديد: رصيد تسوية سنة سابقة يُعدّ ضريبة مدفوعة فيُردّ في ديسمبر التالي.
٨ عالٍ/جديد: رصيد التسوية يُخصم في دورتين محسوبتين غير مرحلتين.
"""

from datetime import date, timedelta
from decimal import Decimal

from core.models import FiscalYear
from core.services import create_fiscal_year
from hr.models import (
    BonusLine,
    BonusRun,
    PayrollComponent,
    PayrollCycle,
    PayrollResult,
    PayrollResultLine,
)
from hr.services import (
    annual_income_tax,
    bonus_marginal_tax,
    calculate_payroll_cycle,
    resolve_tax_config,
)
from hr.tests import HrTestBase

DEC_2026 = (date(2026, 12, 1), date(2026, 12, 31))
NOV_2026 = (date(2026, 11, 1), date(2026, 11, 30))
JAN_2027 = (date(2027, 1, 1), date(2027, 1, 31))
FEB_2027 = (date(2027, 2, 1), date(2027, 2, 28))
DEC_2027 = (date(2027, 12, 1), date(2027, 12, 31))


class _BonusMixin:
    def _bonus_component(self):
        component = PayrollComponent.objects.filter(company=self.company, code="BONUS-PERF").first()
        if component is None:
            component = PayrollComponent.objects.create(
                company=self.company,
                code="BONUS-PERF",
                name_ar="مكافأة أداء",
                kind=PayrollComponent.Kind.EARNING,
                method=PayrollComponent.Method.FIXED,
                affects_taxable_base=True,
                affects_insurance_base=False,
            )
        return component

    def _bonus(self, employee, amount, start, end):
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة",
            component=self._bonus_component(),
            status=BonusRun.Status.APPROVED,
            value=Decimal(amount),
            target_period_start=start,
            target_period_end=end,
        )
        BonusLine.objects.create(run=run, employee=employee, amount=Decimal(amount))
        return run

    def _cycle_for(self, period):
        end = period[1]
        return self._cycle(period=period, payment=str(end + timedelta(days=5)))

    def _lines(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line for line in result.lines.all()}

    def _tax_config(self, period_end):
        return resolve_tax_config(self.company.country, period_end, company=self.company)

    def _exemption(self, period_end):
        return Decimal(str(self._tax_config(period_end)["annual_personal_exemption"]))


class SickDeductionPostingTests(HrTestBase):
    """بند ١٧: يوم مرضية واحد كان يوقف ترحيل دورة الشركة."""

    def test_sick_deduction_posts_without_a_payable_account(self):
        employee = self._employee(code="E-SICK", basic="30000", insurance_wage="30000")
        # ٥ أيام مرضية: أول شريحة ٧٥٪ ⇒ استقطاع ٢٥٪ من أجر اليوم.
        employee.leave_requests.create(
            employee=employee,
            kind="sick",
            start_date=date(2027, 1, 4),
            end_date=date(2027, 1, 8),
            days=Decimal("5"),
            status="approved",
        )
        cycle_id = self._cycle()
        # قبل الإصلاح: ترحيل الدورة يفشل برسالة «عنصر الاستقطاع ... بلا حساب مستحقات».
        self._run_cycle_to(cycle_id, "posted")

        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        lines = {line.code_snapshot: line for line in result.lines.all()}
        self.assertIn("SICK-DED", lines)
        sick = lines["SICK-DED"].amount
        self.assertGreater(sick, Decimal("0"))

        entry = PayrollCycle.objects.get(pk=cycle_id).journal_entry
        expense_lines = [line for line in entry.lines.all() if line.account.code == "6200"]
        debit = sum((line.debit for line in expense_lines), Decimal("0"))
        credit = sum((line.credit for line in expense_lines), Decimal("0"))
        # مصروف المرتب الصافي = الأساسي ناقص الجزء غير المدفوع من المرضية.
        self.assertEqual(debit - credit, lines["BASIC"].amount - sick)
        total_debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        total_credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(total_debit, total_credit)


class DecemberBonusTaxNotDoubleDeductedTests(_BonusMixin, HrTestBase):
    """بند ١: مكافأة ديسمبر تُخصم ضريبتها في TAX-BONUS ثم مرة ثانية في التسوية."""

    def test_december_settlement_counts_the_current_bonus_tax_as_paid(self):
        employee = self._employee(code="E-B1", basic="30000", insured=False, insurance_wage="0", hire="2026-01-01")
        self._bonus(employee, "60000", DEC_2026[0], DEC_2026[1])
        cycle_id = self._cycle_for(DEC_2026)
        calculate_payroll_cycle(cycle_id, actor=self.user)

        lines = self._lines(cycle_id, employee)
        self.assertIn("TAX-BONUS", lines, "الدورة لم تحسب ضريبة المكافأة — التست لا يقيس ما يدّعي")
        bonus_tax = lines["TAX-BONUS"].amount
        self.assertEqual(bonus_tax, Decimal("13500.00"))

        # الوعاء السنوي = وعاء الدورة + المكافأة − الإعفاء (٣٠٬٠٠٠ + ٦٠٬٠٠٠ − ٢٠٬٠٠٠).
        base = Decimal(lines["TAX"].calculation_snapshot["taxable_base"])
        annual_base = (base + Decimal("60000") - self._exemption(DEC_2026[1])) / Decimal("10")
        annual_base = annual_base.to_integral_value(rounding="ROUND_DOWN") * Decimal("10")
        due = annual_income_tax(annual_base, self._tax_config(DEC_2026[1]))
        paid = lines["TAX"].amount + bonus_tax

        settle = lines["TAX-SETTLE"]
        self.assertEqual(settle.kind_snapshot, "earning", "التسوية يجب أن تردّ الفارق لا تخصمه")
        # قبل الإصلاح: ردّ ١٣٬٥٠٤٫١٧ فقط (خصم مزدوج لضريبة المكافأة ١٣٬٥٠٠).
        self.assertEqual(settle.amount, paid - due)


class BonusTaxWindowTests(_BonusMixin, HrTestBase):
    """بند ٢: وعاء المكافأة التراكمي يجب أن يكون ميلاديًا كالتسوية السنوية."""

    def test_january_bonus_ignores_bonuses_from_the_previous_calendar_year(self):
        # سنة مالية يوليو–يونيو: مكافأة نوفمبر ٢٠٢٦ داخل السنة المالية وحدها.
        FiscalYear.objects.create(
            company=self.company,
            name="2026/27",
            start_date=date(2026, 7, 1),
            end_date=date(2027, 6, 30),
        )
        employee = self._employee(code="E-FY", basic="30000", insured=False, insurance_wage="0", hire="2026-01-01")

        nov = self._cycle_for(NOV_2026)
        self._bonus(employee, "100000", NOV_2026[0], NOV_2026[1])
        calculate_payroll_cycle(nov, actor=self.user)
        PayrollCycle.objects.filter(pk=nov).update(status=PayrollCycle.Status.POSTED)

        jan = self._cycle_for(JAN_2027)
        self._bonus(employee, "60000", JAN_2027[0], JAN_2027[1])
        calculate_payroll_cycle(jan, actor=self.user)

        lines = self._lines(jan, employee)
        self.assertIn("TAX-BONUS", lines)
        base = Decimal(lines["TAX"].calculation_snapshot["taxable_base"])
        expected = bonus_marginal_tax(base, Decimal("0"), Decimal("60000"), {"tax": self._tax_config(JAN_2027[1])})
        # قبل الإصلاح: مكافأة نوفمبر تدخل الوعاء فتصعد شريحة مكافأة يناير.
        self.assertEqual(lines["TAX-BONUS"].amount, expected)


class CarriedTaxAcrossYearsTests(_BonusMixin, HrTestBase):
    """بند ٧: رصيد تسوية سنة سابقة لا يُعدّ ضريبة مدفوعة في السنة الجديدة."""

    def _posted_settlement_with_carry(self, employee, carry, year):
        period = (date(year, 12, 1), date(year, 12, 31))
        cycle_id = self._cycle(period=period, payment=str(period[1] + timedelta(days=5)))
        self._run_cycle_to(cycle_id, "approved")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        # محاكاة تسوية ديسمبر التي خرجت برصيد مرحّل (كما في HR-6ب).
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="deduction",
            amount=Decimal("0"),
            display_only=True,
            calculation_snapshot={
                "annual_settlement": True,
                "carry_forward": str(carry),
                "annual_year": year,
            },
        )
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return cycle_id

    def _year_paid_tax(self, employee, year):
        total = Decimal("0")
        results = PayrollResult.objects.filter(
            employee=employee,
            cycle__period_end__year=year,
            cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        )
        for result in results:
            for line in result.lines.filter(code_snapshot__startswith="TAX"):
                if line.code_snapshot == "TAX-SETTLE-CARRY":
                    continue
                amount = Decimal(str(line.amount or 0))
                total += -amount if line.kind_snapshot == "earning" else amount
        return total

    def test_carried_tax_deducted_in_january_is_not_refunded_in_december(self):
        create_fiscal_year(self.company, 2026)
        employee = self._employee(code="E-CR", basic="30000", insured=False, insurance_wage="0", hire="2026-01-01")
        self._posted_settlement_with_carry(employee, "1000.00", 2026)

        jan = self._cycle_for(JAN_2027)
        self._run_cycle_to(jan, "posted")
        jan_lines = self._lines(jan, employee)
        self.assertEqual(jan_lines["TAX-SETTLE-CARRY"].amount, Decimal("1000.00"))

        dec = self._cycle_for(DEC_2027)
        calculate_payroll_cycle(dec, actor=self.user)
        lines = self._lines(dec, employee)

        paid = self._year_paid_tax(employee, 2027) + lines["TAX"].amount
        annual_base = (Decimal("30000") + Decimal("30000") - self._exemption(DEC_2027[1])) / Decimal("10")
        annual_base = annual_base.to_integral_value(rounding="ROUND_DOWN") * Decimal("10")
        due = annual_income_tax(annual_base, self._tax_config(DEC_2027[1]))
        settle = lines["TAX-SETTLE"]
        self.assertEqual(settle.kind_snapshot, "earning")
        # قبل الإصلاح: الردّ أكبر بألف جنيه (الرصيد المرحّل عُدّ ضريبة مدفوعة).
        self.assertEqual(settle.amount, paid - due)


class CarriedTaxReservedOnceTests(_BonusMixin, HrTestBase):
    """بند ٨: رصيد التسوية يُحجز من أول دورة تحمله لا من الترحيل."""

    def test_two_calculated_cycles_do_not_both_deduct_the_carry(self):
        create_fiscal_year(self.company, 2026)
        employee = self._employee(code="E-CR2", basic="30000", insured=False, insurance_wage="0", hire="2026-01-01")

        dec_2026 = self._cycle(period=DEC_2026, payment="2027-01-05")
        self._run_cycle_to(dec_2026, "approved")
        result = PayrollResult.objects.get(cycle_id=dec_2026, employee=employee)
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="deduction",
            amount=Decimal("0"),
            display_only=True,
            calculation_snapshot={
                "annual_settlement": True,
                "carry_forward": "1000.00",
                "annual_year": 2026,
            },
        )
        resp = self.client.post(f"/api/hr/payroll-cycles/{dec_2026}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        jan = self._cycle_for(JAN_2027)
        calculate_payroll_cycle(jan, actor=self.user)
        feb = self._cycle_for(FEB_2027)
        calculate_payroll_cycle(feb, actor=self.user)

        jan_lines = self._lines(jan, employee)
        feb_lines = self._lines(feb, employee)
        self.assertEqual(jan_lines["TAX-SETTLE-CARRY"].amount, Decimal("1000.00"))
        # قبل الإصلاح: فبراير يقرأ الدورة المرحّلة فقط فيخصم الألف تاني.
        self.assertNotIn("TAX-SETTLE-CARRY", feb_lines)
