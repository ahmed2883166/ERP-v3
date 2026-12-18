"""بند M-048 (مراجعة 18/12) — لا تسوية ضريبية سنوية تراكمية.

الحساب الشهري يطبّق شرائح الضريبة على الوعاء السنوي المكافئ (الشهري × 12)،
فموظف بدأ ١٦ يناير تُخصم منه ضريبة لا تعرف أنه لن يعمل ١٢ شهرًا، ومن ينتهي
في نصف السنة لا يُصحَّح له شيء. التسوية تُقارن الضريبة السنوية على الوعاء
التراكمي الفعلي (من الدورات المرحّلة أو المصروفة) بالمخصوم فعلًا.
"""

import datetime
from decimal import Decimal

from hr.models import PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")
NOV_2027 = ("2027-11-01", "2027-11-30")
APR_2027 = ("2027-04-01", "2027-04-30")
JUL_2027 = ("2027-07-01", "2027-07-31")
DEC_2027 = ("2027-12-01", "2027-12-31")


class AnnualTaxSettlementTests(HrTestBase):
    def _settle(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def _post(self, cycle_id):
        self._run_cycle_to(cycle_id, "posted")

    def _approve_without_recalculating(self, cycle_id):
        """اعتماد بلا إعادة احتساب — يحفظ سطر التسوية المحقون في التست."""
        self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/send_to_review/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_hire_in_december_gets_a_refund(self):
        # بدأ ١ ديسمبر: الضريبة الشهرية حُسبت على وعاء سنة كاملة (×12)،
        # والوعاء التراكمي الفعلي شهر واحد — الفرق رد للموظف.
        employee = self._employee(code="E941", basic="30000", insured=False, insurance_wage="0", hire="2027-12-01")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        calculate_payroll_cycle(dec, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=dec, employee=employee)
        settlement = [line for line in result.lines.all() if line.code_snapshot == "TAX-SETTLE"]
        self.assertEqual(len(settlement), 1)
        self.assertEqual(settlement[0].kind_snapshot, "earning")
        self.assertLess(Decimal(settlement[0].calculation_snapshot["annual_adjustment"]), 0)

    def test_zero_tax_april_does_not_settle_before_december(self):
        employee = self._employee(code="E942", basic="9000", insured=False, insurance_wage="0")
        apr = self._cycle(period=APR_2027, payment="2027-05-05")
        calculate_payroll_cycle(apr, actor=self.user)
        self.assertNotIn("TAX-SETTLE", self._settle(apr, employee))

    def test_leaving_mid_year_triggers_the_settlement(self):
        employee = self._employee(code="E943", basic="30000", insured=False, insurance_wage="0")
        employee.termination_date = datetime.date(2027, 7, 31)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["termination_date", "employment_status"])
        jan = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._post(jan)
        jul = self._cycle(period=JUL_2027, payment="2027-08-05")
        calculate_payroll_cycle(jul, actor=self.user)
        self.assertIn("TAX-SETTLE", self._settle(jul, employee))

    def test_unposted_cycles_in_the_year_block_the_settlement(self):
        employee = self._employee(code="E944", basic="30000", insured=False, insurance_wage="0")
        # دورة محسوبة غير مرحّلة في نفس السنة.
        stray = self._cycle(period=APR_2027, payment="2027-05-05")
        calculate_payroll_cycle(stray, actor=self.user)
        self.assertEqual(PayrollCycle.objects.get(pk=stray).status, PayrollCycle.Status.CALCULATED)
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            calculate_payroll_cycle(dec, actor=self.user)

    def test_duplicate_cycle_for_the_same_period_is_refused(self):
        from django.db import IntegrityError, transaction

        from hr.models import PayrollCycle

        self._employee(code="E951", basic="30000", insured=False, insurance_wage="0")
        self._cycle(period=DEC_2027, payment="2028-01-05")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PayrollCycle.objects.create(
                    company=self.company,
                    period_start=datetime.date(2027, 12, 1),
                    period_end=datetime.date(2027, 12, 31),
                    payment_date=datetime.date(2028, 1, 5),
                    rule_set=self.ruleset,
                )

    def test_posting_an_older_cycle_after_a_newer_one_is_refused(self):
        from django.core.exceptions import ValidationError

        from hr.services import post_payroll_cycle

        self._employee(code="E953", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        self._run_cycle_to(dec, "posted")
        calculate_payroll_cycle(nov, actor=self.user)
        self._run_cycle_to(nov, "approved")
        with self.assertRaises(ValidationError):
            post_payroll_cycle(nov, actor=self.user)

    def test_positive_settlement_credits_the_tax_account_and_reduces_net(self):
        from decimal import Decimal as D

        from hr.models import PayrollResult, PayrollResultLine
        from hr.services import post_payroll_cycle

        employee = self._employee(code="E954", basic="30000", insured=False, insurance_wage="0")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        calculate_payroll_cycle(dec, actor=self.user)
        result = PayrollResult.objects.get(cycle=dec, employee=employee)
        net_before = result.net_pay
        # سطر تسوية استقطاع كما يُنتجه المحرك عند تسوية موجبة.
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="deduction",
            amount=D("1500.00"),
            calculation_snapshot={"annual_settlement": True, "annual_adjustment": "1500.00"},
        )
        result.employee_deductions_total = result.employee_deductions_total + D("1500.00")
        result.net_pay = result.net_pay - D("1500.00")
        result.save(update_fields=["employee_deductions_total", "net_pay"])

        self._approve_without_recalculating(dec)
        post_payroll_cycle(dec, actor=self.user)

        from accounting.models import JournalLine

        entries = JournalLine.objects.filter(
            entry__source_type="payroll", entry__source_id=str(dec)
        )
        settlement_lines = [line for line in entries if "تسوية ضريبية" in (line.description or "")]
        self.assertTrue(
            settlement_lines,
            [(line.description, str(line.debit), str(line.credit)) for line in entries],
        )
        amounts = [(line.description, str(line.debit), str(line.credit)) for line in entries]
        # الاستقطاع يُقيَّد دائنًا على حساب الضريبة المستحقة (والردّ مدين).
        self.assertIn(D("1500.00"), [line.credit for line in settlement_lines], amounts)
        self.assertEqual(result.net_pay, net_before - D("1500.00"))

    def test_journal_stays_balanced_after_a_settlement(self):
        from decimal import Decimal as D

        from hr.models import PayrollResult, PayrollResultLine
        from hr.services import post_payroll_cycle

        self._employee(code="E955", basic="30000", insured=False, insurance_wage="0")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        calculate_payroll_cycle(dec, actor=self.user)
        result = PayrollResult.objects.get(cycle=dec)
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="earning",
            amount=D("800.00"),
            calculation_snapshot={"annual_settlement": True, "annual_adjustment": "-800.00"},
        )
        result.earnings_total = result.earnings_total + D("800.00")
        result.net_pay = result.net_pay + D("800.00")
        result.save(update_fields=["earnings_total", "net_pay"])
        self._approve_without_recalculating(dec)
        post_payroll_cycle(dec, actor=self.user)

        from accounting.models import JournalLine

        entries = JournalLine.objects.filter(
            entry__source_type="payroll", entry__source_id=str(dec)
        )
        self.assertEqual(sum(line.debit for line in entries), sum(line.credit for line in entries))

    def test_approved_cycle_without_posting_can_be_recalculated(self):
        from hr.models import PayrollCycle

        self._employee(code="E956", basic="30000", insured=False, insurance_wage="0")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        self._run_cycle_to(dec, "approved")
        cycle = PayrollCycle.objects.get(pk=dec)
        self.assertEqual(cycle.status, PayrollCycle.Status.APPROVED)
        # إعادة الاحتساب مسموحة (مفيش ترحيل حالي) وترجّع الدورة محسوبة بلا اعتماد.
        calculate_payroll_cycle(dec, actor=self.user)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.CALCULATED)
        self.assertIsNone(cycle.approved_by)
        self.assertIsNone(cycle.approved_at)

    def test_approved_unposted_cycle_blocks_the_settlement(self):
        from django.core.exceptions import ValidationError

        self._employee(code="E957", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        self._run_cycle_to(nov, "approved")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        with self.assertRaises(ValidationError):
            calculate_payroll_cycle(dec, actor=self.user)

    def test_chronological_guard_message_is_actionable(self):
        from django.core.exceptions import ValidationError

        from hr.services import post_payroll_cycle

        self._employee(code="E958", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        self._run_cycle_to(dec, "posted")
        calculate_payroll_cycle(nov, actor=self.user)
        self._run_cycle_to(nov, "approved")
        with self.assertRaises(ValidationError) as caught:
            post_payroll_cycle(nov, actor=self.user)
        message = str(caught.exception)
        self.assertIn("اعكس", message)
        self.assertIn("أعد احتسامها", message)

    def test_full_recovery_path_reorders_cycles_and_refreshes_the_settlement(self):
        """اعكس الأحدث → رحّل الأقدم → أعد احتسام الأحدث → رحّله، والتسوية تتحدّث."""
        from hr.models import PayrollCycle, PayrollResult
        from hr.services import post_payroll_cycle

        employee = self._employee(code="E959", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")

        # الحالة الأولى: ديسمبر مرحّلة، ونوفمبر محسوبة ومعتمدة — الترحيل مرفوض.
        self._run_cycle_to(dec, "posted")
        # قيمة التسوية قبل أن يدخل نوفمبر في الحساب (تُلتقط قبل إعادة الاحتساب).
        first_result = PayrollResult.objects.get(cycle_id=dec, employee=employee)
        first_line = first_result.lines.filter(code_snapshot="TAX-SETTLE").first()
        self.assertIsNotNone(first_line, "ديسمبر وحدها لازم تطلع سطر تسوية (استرداد شهر واحد)")
        before = Decimal(str((first_line.calculation_snapshot or {}).get("annual_adjustment") or 0))
        nov_tax = Decimal("0")
        calculate_payroll_cycle(nov, actor=self.user)
        self._run_cycle_to(nov, "approved")
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            post_payroll_cycle(nov, actor=self.user)

        # ١) اعكس ترحيل ديسمبر.
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/payroll-cycles/{dec}/reverse_posting/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(PayrollCycle.objects.get(pk=dec).status, PayrollCycle.Status.APPROVED)

        # ٢) رحّل الأقدم (نوفمبر).
        self._run_cycle_to(nov, "approved")
        post_payroll_cycle(nov, actor=self.user)
        self.assertEqual(PayrollCycle.objects.get(pk=nov).status, PayrollCycle.Status.POSTED)
        nov_result = PayrollResult.objects.get(cycle_id=nov, employee=employee)
        nov_tax = Decimal(str(nov_result.lines.get(code_snapshot="TAX").amount))

        # ٣) أعد احتسام ديسمبر (اعتماد ملغي) واعتمده ورحّله.
        calculate_payroll_cycle(dec, actor=self.user)
        self.assertEqual(PayrollCycle.objects.get(pk=dec).status, PayrollCycle.Status.CALCULATED)
        self._run_cycle_to(dec, "approved")
        post_payroll_cycle(dec, actor=self.user)
        self.assertEqual(PayrollCycle.objects.get(pk=dec).status, PayrollCycle.Status.POSTED)

        # ٤) التسوية في ديسمبر شافت نوفمبر المرحّلة: القيمة نفسها اتغيّرت،
        # لا مجرد وجود السطر. قبل ترحيل نوفمبر كان السطر استرداد شهر واحد
        # (−5,104.17)، وبعده صار استرداد شهرين (−10,208.34) — الفرق هو ضريبة
        # نوفمبر بالحرف، فلو التسوية تجاهلته ما كانش الرقم اتحرك.
        result = PayrollResult.objects.get(cycle_id=dec, employee=employee)
        after_line = result.lines.get(code_snapshot="TAX-SETTLE")
        after = Decimal(str(after_line.calculation_snapshot["annual_adjustment"]))
        self.assertEqual(nov_tax, Decimal("5104.17"))
        # ديسمبر وحدها: استرداد ضريبة شهر واحد. بعد ترحيل نوفمبر: ضعف الاسترداد،
        # فالفرق هو ضريبة نوفمبر بالحرف — لو التسوية تجاهلت نوفمبر ما كانش اتغيّر.
        self.assertEqual(before, -nov_tax)
        self.assertEqual(after, before - nov_tax)

    def test_approved_cycle_recalculation_with_inactive_ruleset_keeps_the_approval(self):
        """الفاليديشن جوه المعاملة: فشل إعادة احتساب معتمدة ما يسيبش الدورة
        محسوبة باعتماد ممسوح (كانت النتيجة دي بالظبط لو الديكوريتور اتمسح)."""
        from django.core.exceptions import ValidationError

        self._employee(code="E961", basic="30000", insured=False, insurance_wage="0")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        self._run_cycle_to(dec, "approved")
        cycle = PayrollCycle.objects.get(pk=dec)
        approved_by, approved_at = cycle.approved_by_id, cycle.approved_at
        results_before = PayrollResult.objects.filter(cycle_id=dec).count()

        ruleset = cycle.rule_set
        ruleset.is_active = False
        ruleset.save(update_fields=("is_active",))

        with self.assertRaises(ValidationError):
            calculate_payroll_cycle(dec, actor=self.user)

        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.APPROVED)
        self.assertEqual(cycle.approved_by_id, approved_by)
        self.assertEqual(cycle.approved_at, approved_at)
        self.assertEqual(PayrollResult.objects.filter(cycle_id=dec).count(), results_before)
