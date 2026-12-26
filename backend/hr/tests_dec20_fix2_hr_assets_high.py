"""دفعة ٢ — باقي العالي في HR/أصول/استحقاقات (خارج مخصص EOS ومكوّنات الأصل).

مصر-٣/سعودية-٣ قص كتلة الشهر الجزئي، مصر-٥ حدود مؤرخة وتأكيد
carried_forward، سعودية-٤/إجازات-٤ حالة تأمين مؤرخة بلا كتابة ملف،
إجازات-٣ تحذير خفض سياسة الإجازة، إجازات-٦ تغطية إقفال بالأيام وفرع
قيد مخصص الإجازات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from audit.models import AuditLog
from core.models import FiscalYear
from core.services import create_fiscal_year
from hr.models import Employee, EmployeeInsuranceEvent, PayrollCycle, PayrollResult
from hr.services import (
    assign_default_components,
    calculate_payroll_cycle,
    insurance_base_for_period,
    insurance_config_for,
    post_leave_provision,
    record_insurance_event,
)
from hr.tests import HrTestBase, make_company

MIN_BASE = Decimal("2700")
MAX_BASE = Decimal("16700")


class PartialMonthInsuranceClampTests(HrTestBase):
    """مصر-٣: كتلة الشهر الجزئي لا تقص الأساس النهائي ثانيةً."""

    def test_employer_share_uses_the_prorated_base(self):
        employee = self._employee(code="F2-3A", basic="2700", insured=True, insurance_wage="2700", hire="2027-04-16")
        cycle_id = self._cycle(period=("2027-04-01", "2027-04-30"), payment="2027-05-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        # الأساس ١٣٥٠: موظف ١٤٨٫٥٠ وصاحب عمل ٢٥٣٫١٣ — القص الثاني
        # كان يرفع صاحب العمل لشهر كامل ٥٠٦٫٢٥.
        self.assertEqual(result.lines.get(code_snapshot="INS-EMP").amount, Decimal("148.50"))
        self.assertEqual(result.lines.get(code_snapshot="INS-EMPR").amount, Decimal("253.13"))


class SaudiPartialMonthInsuranceClampTests(TestCase):
    """سعودية-٣: نفس القص الثاني في GOSI."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR", username="admin-f2sa")
        create_fiscal_year(cls.company, 2027)

    def test_employer_share_uses_the_prorated_base(self):
        from hr.models import PayrollRuleSet

        employee = Employee.objects.create(
            company=self.company,
            code="F2-SA3",
            full_name_ar="موظف سعودي",
            branch=self.branch,
            hire_date=datetime.date(2027, 4, 30),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("10000"),
            is_saudi_national=True,
        )
        assign_default_components(employee)
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 4, 1),
            period_end=datetime.date(2027, 4, 30),
            payment_date=datetime.date(2027, 5, 5),
            rule_set=PayrollRuleSet.objects.get(company=self.company),
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        result = PayrollResult.objects.get(cycle=cycle, employee=employee)
        # يوم واحد: الأساس ١٠٠٠٠/٣٠ = ٣٣٣٫٣٣، صاحب العمل ١١٫٧٥٪ =
        # ٣٩٫١٧ — القص الثاني كان يرفعه للحد الأدنى ١٥٠٠ فيعطي ١٧٦٫٢٥.
        self.assertEqual(result.lines.get(code_snapshot="INS-EMPR").amount, Decimal("39.17"))


class DatedInsuranceStateTests(HrTestBase):
    """سعودية-٤/إجازات-٤: إعادة احتساب قديم بالحالة المؤرخة، والملف لا يُمسّ."""

    def test_recalculation_before_suspension_uses_dated_state_and_keeps_the_file(self):
        employee = self._employee(code="F2-4A", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01")
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.SUSPEND,
            event_date=datetime.date(2027, 7, 1),
        )
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)

        # الأساس المؤرخ: مارس مؤمَّن، أغسطس موقوف — رغم أن البطاقة اليوم موقوفة.
        march = insurance_base_for_period(
            employee, datetime.date(2027, 3, 1), datetime.date(2027, 3, 31), min_base=MIN_BASE, max_base=MAX_BASE
        )
        august = insurance_base_for_period(
            employee, datetime.date(2027, 8, 1), datetime.date(2027, 8, 31), min_base=MIN_BASE, max_base=MAX_BASE
        )
        self.assertEqual(march, Decimal("10000.0000"))
        self.assertEqual(august, Decimal("0.00"))

        cycle_id = self._cycle(period=("2027-03-01", "2027-03-31"), payment="2027-04-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        self.assertEqual(result.lines.get(code_snapshot="INS-EMP").amount, Decimal("1100.00"))
        # الملف لم يُقلب لحالة مارس.
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)
        self.assertEqual(employee.insurance_wage, Decimal("10000.00"))


def add_insurance_version(test, valid_from, valid_to, min_base, max_base):
    """يضيف إصدار تأمينات مؤرخًا لحزمة مصر في القاعدة (ويُنظَّف بعد التست)."""
    from decimal import Decimal

    from countries.models import CountryPack, PackInsuranceVersion

    pack = CountryPack.objects.get(version="EG-2026.1")
    row = PackInsuranceVersion.objects.create(
        pack=pack,
        valid_from=valid_from,
        valid_to=valid_to,
        confirmed=True,
        source="اختبار",
        min_base=Decimal(str(min_base)),
        max_base=Decimal(str(max_base)),
        employee_rate=Decimal("11"),
        employer_rate=Decimal("18.75"),
    )
    test.addCleanup(lambda: PackInsuranceVersion.objects.filter(pk=row.pk).delete())
    return row


class EgyptDatedInsurancePackTests(HrTestBase):
    """مصر-٥: إصدار مؤرخ أحدث يُقرأ، وcarried_forward بتأكيد مسجَّل."""

    def test_a_newer_confirmed_pack_entry_beats_the_stored_copy(self):
        employee = self._employee(code="F2-5A", basic="30000", insured=True, insurance_wage="30000")
        stored = {
            "insurance_version": "2026-01-01",
            "insurance": {"min_base": "2700", "max_base": "16700", "employee_rate": "11", "employer_rate": "18.75"},
        }
        # الإصدار الأحدث يُضاف صفًّا في حزمة البلد في قاعدة البيانات —
        # المحرك يقرأ الحزمة، لا قاموسًا في الذاكرة.
        row = add_insurance_version(
            self,
            valid_from=datetime.date(2027, 1, 1),
            valid_to=datetime.date(2027, 12, 31),
            min_base="3000",
            max_base="18000",
        )
        config = insurance_config_for(self.company, employee, on_date=datetime.date(2027, 3, 1), stored=stored)
        self.assertEqual(config["min_base"], "3000")
        self.assertEqual(config["max_base"], "18000")
        # إعداد يدوي بلا نسخة مخزّنة لا يُستبدل بالحزمة.
        manual = {"insurance": dict(stored["insurance"])}
        config = insurance_config_for(self.company, employee, on_date=datetime.date(2027, 3, 1), stored=manual)
        self.assertEqual(config["min_base"], "2700")
        row.delete()

    def test_carried_forward_confirmation_is_explicit_and_audited(self):
        self._employee(code="F2-5B", basic="10000", insured=True, insurance_wage="10000")
        cycle_id = self._cycle(period=("2027-01-01", "2027-01-31"), payment="2027-02-05")
        result = calculate_payroll_cycle(cycle_id, actor=self.user, confirm_carried_forward_insurance=True)
        self.assertEqual(result["insurance_pack_status"], "carried_forward")
        self.assertTrue(result["insurance_carried_forward_confirmed"])
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company,
                action="confirm",
                resource_type="payroll_cycle",
                object_id=cycle_id,
                details__event="carried_forward_insurance_confirmed",
            ).exists()
        )


class LeavePolicyWarningTests(HrTestBase):
    """إجازات-٣: الخفض وفرض سقف الترحيل يحذّران كالرفع."""

    def test_lowering_entitlement_warns(self):
        resp = self.client.put(
            f"/api/hr/leave-policy/?company={self.company.pk}",
            {"annual_days": 15},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(any("خفّضت" in warning for warning in resp.data["warnings"]), resp.data)

    def test_imposing_a_carryover_cap_warns(self):
        # الافتراضي صفر = لا ترحيل؛ فرض سقف يكون من «بلا سقف» (فارغ).
        resp = self.client.put(
            f"/api/hr/leave-policy/?company={self.company.pk}",
            {"carryover_max_days": None},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.put(
            f"/api/hr/leave-policy/?company={self.company.pk}",
            {"carryover_max_days": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(any("فرضت" in warning for warning in resp.data["warnings"]), resp.data)


class ClosingCoverageAndProvisionBranchTests(HrTestBase):
    """إجازات-٦: تغطية بالأيام لا بالتداخل، وفرع على قيد المخصص."""

    def test_a_one_day_cycle_does_not_cover_two_months(self):
        self._employee(code="F2-6A", hire="2027-01-01")
        PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 31),
            period_end=datetime.date(2027, 2, 1),
            payment_date=datetime.date(2027, 2, 5),
        )
        fiscal_year = FiscalYear.objects.get(company=self.company, start_date__year=2027)
        blockers = {blocker["kind"]: blocker for blocker in pre_close_check(self.company, fiscal_year)}
        labels = [item["label"] for item in blockers["payroll_months_missing"]["items"]]
        self.assertIn("2027-01", labels)
        self.assertIn("2027-02", labels)

    def test_leave_provision_lines_carry_the_employee_branch(self):
        self._employee(code="F2-6B", basic="30000", hire="2020-01-01")
        result = post_leave_provision(self.company, as_of=datetime.date(2027, 12, 31), actor=self.user)
        self.assertIsNotNone(result["entry_id"])
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.get(pk=result["entry_id"])
        branch_ids = set(entry.lines.values_list("branch_id", flat=True))
        self.assertEqual(branch_ids, {self.branch.pk})
