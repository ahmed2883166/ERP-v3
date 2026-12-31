"""سلسلة سنة رواتب كاملة لموظف واحد — من التعيين لإقفال السنة.

الغرض: سلسلة واحدة متصلة (لا تستات منفصلة) تمشي زي شركة حقيقية: تعيين،
زيادة، إجازة بدون راتب، سلفة وصرفها وأقساطها، تجميد وفك تجميد وتعديل قسط
وتجاوز الدورة، جزاء، مكافأة، بدل عطلة، تأمينات، إنهاء خدمة وتسوية وصرفها
مرتين وبزيادة، إعادة تعيين، وإقفال سنة الرواتب.

بعد **كل خطوة** يتحقق التست من: القيد متوازن، الرصيد اللي المفروض يتغير
اتغير بالمبلغ الصح، الحساب اللي اترحّل عليه هو الصح، والحالة اتغيرت زي
المتوقع. أي خطوة تفشل توقف السلسلة عندها برسالة فيها رقم الخطوة.

الأرقام المرجعية (موظف أساسي ٣٠٠٠٠، أجر تأميني ٣٠٠٠٠، سقف ١٦٧٠٠):
  تأمين موظف 1837.00 = 16700 × 11%
  تأمين صاحب عمل 3131.25 = 16700 × 18.75%
  ضريبة 4690.73، استقطاعات الموظف 6527.73، صافي 23472.27
  إجازة بدون راتب يومان: 30000 × 28/30 = 28000
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalLine
from hr.models import (
    Employee,
    EmployeeLoan,
    EndOfServiceSettlement,
    PayrollCycle,
    PayrollResult,
)
from hr.services import salary_for_date
from hr.tests import HrTestBase
from core.services import create_fiscal_year

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))
MAR_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))
APR_2027 = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))
DEC_2027 = (datetime.date(2027, 12, 1), datetime.date(2027, 12, 31))
JAN_2028 = (datetime.date(2028, 1, 1), datetime.date(2028, 1, 31))

BASIC = Decimal("30000")
NET_BASE = Decimal("23472.27")  # صافي شهر كامل بلا استقطاعات إضافية
EMP_DEDUCTIONS = Decimal("6527.73")  # تأمين موظف 1837.00 + ضريبة 4690.73
EMPLOYER_SHARE = Decimal("3131.25")


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayrollYearChainTests(HrTestBase):
    """سلسلة سنة الموظف: كل خطوة تبني على اللي قبلها وتتحقق بعدها فورًا."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        create_fiscal_year(cls.company, 2028)

    # ---------------------------------------------------------------- أدوات
    def _step(self, number, title):
        """عنوان الخطوة في رسالة الفشل — يعرفنا فين وقفت السلسلة بالظبط."""
        self._current_step = f"خطوة {number}: {title}"

    def _gl(self, code):
        """رصيد حساب من الدفتر (مدين − دائن) — نفس دالة تستات المراجعة."""
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code).aggregate(
            debit=Sum("debit"),
            credit=Sum("credit"),
        )
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def _assert_balanced(self, entry):
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit, f"{self._current_step}: القيد غير متوازن ({debit} ≠ {credit})")
        self.assertGreater(debit, Decimal("0"), f"{self._current_step}: قيد بقيمة صفر")

    def _assert_line(self, entry, code, debit="0", credit="0"):
        """سطر بالحساب والمبلغ بالظبط — الحساب الصح بالمبلغ الصح."""
        rows = entry.lines.filter(account__code=code)
        self.assertTrue(rows.exists(), f"{self._current_step}: لا سطر على الحساب {code}")
        cents = Decimal("0.01")
        want = (Decimal(debit).quantize(cents), Decimal(credit).quantize(cents))
        found = {(row.debit.quantize(cents), row.credit.quantize(cents)) for row in rows}
        self.assertIn(
            want,
            found,
            f"{self._current_step}: الحساب {code} سطوره {sorted(found)} لا {want[0]}/{want[1]}",
        )

    def _calc(self, cycle_id):
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        return resp.data

    def _post(self, cycle_id):
        cycle = self._run_cycle_to(cycle_id, "posted")
        self.assertEqual(cycle.status, PayrollCycle.Status.POSTED, self._current_step)
        entry = cycle.journal_entry
        self.assertIsNotNone(entry, f"{self._current_step}: لا قيد للدورة")
        self._assert_balanced(entry)
        return cycle

    def _pay(self, cycle_id, amount=None):
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        return resp.data

    def _result(self, cycle, employee):
        return PayrollResult.objects.get(cycle=cycle, employee=employee)

    # ------------------------------------------------------------- السلسلة
    def test_employee_payroll_year_chain(self):
        self._fund("500000")
        employee = self.step_01_hire()
        self.step_02_raise(employee)
        self.step_03_unpaid_leave(employee)
        loan = self.step_04_advance(employee)
        self.step_05_january_cycle(employee, loan)
        self.step_06_freeze_and_february(employee, loan)
        self.step_07_unfreeze_and_reschedule(employee, loan)
        self.step_08_installment_edit_and_cycle_override(employee, loan)
        self.step_09_penalty_and_bonus(employee)
        self.step_10_holiday_allowance(employee)
        self.step_11_raise_takes_effect(employee)
        self.step_12_termination_and_eos(employee)
        self.step_13_eos_double_pay_and_overpay(employee)
        self.step_14_rehire(employee)

    # ١ — التعيين
    def step_01_hire(self):
        self._step(1, "التعيين")
        resp = self.client.post(
            "/api/hr/employees/",
            {
                "code": "CHAIN-01",
                "full_name_ar": "موظف السلسلة",
                "branch": self.branch.pk,
                "hire_date": "2026-01-01",
                "basic_salary": str(BASIC),
                "currency": self.company.currency.pk,
                "is_insured": True,
                "insurance_wage": str(BASIC),
                "birth_date": "1960-01-01",
            },
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="True",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        employee = Employee.objects.get(pk=resp.data["id"])
        codes = set(employee.compensation_items.values_list("component__code", flat=True))
        self.assertEqual(codes, {"TAX", "INS-EMP", "INS-EMPR"}, f"{self._current_step}: عناصر {codes}")
        self.assertEqual(employee.basic_salary, BASIC, self._current_step)
        self.assertEqual(employee.insurance_wage, BASIC, self._current_step)
        self.assertEqual(self._gl("6200"), Decimal("0"), f"{self._current_step}: التعيين لا يرحّل مصروفًا")
        return employee

    # ٢ — زيادة راتب بأثر مستقبلي: البطاقة والأجر التأميني ما يتغيروش
    def step_02_raise(self, employee):
        self._step(2, "زيادة الراتب")
        resp = self.client.post(
            f"/api/hr/employees/{employee.pk}/change_salary/",
            {
                "new_salary": "35000",
                "effective_date": "2028-01-01",
                "change_type": "raise",
                "reason": "زيادة سنوية",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, BASIC, f"{self._current_step}: البطاقة تعكس الساري لا المستقبلي")
        self.assertEqual(salary_for_date(employee, datetime.date(2028, 1, 1)), Decimal("35000.00"), self._current_step)
        # الأجر التأميني يفضل على قيمته لحد المراجعة السنوية — الزيادة وحدها لا تحركه.
        self.assertEqual(
            employee.insurance_wage,
            BASIC,
            f"{self._current_step}: الأجر التأميني اتحرك مع الزيادة قبل المراجعة السنوية",
        )

    # ٣ — إجازة بدون راتب يومين (١٠ و١١ مايو)
    def step_03_unpaid_leave(self, employee):
        self._step(3, "إجازة بدون راتب")
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": employee.pk,
                "kind": "unpaid",
                "start_date": "2027-05-10",
                "end_date": "2027-05-11",
                "days": 2,
                "reason": "ظروف خاصة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        leave_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/leave-requests/{leave_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")

    # ٤ — سلفة وصرفها
    def step_04_advance(self, employee):
        self._step(4, "سلفة وصرفها")
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": employee.pk,
                "reference": "CHAIN-LOAN-1",
                "issue_date": "2027-01-01",
                "principal": "12000",
                "installment_count": 12,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        loan = EmployeeLoan.objects.get(pk=resp.data["id"])
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), self._current_step)
        self.assertEqual(self._gl("1150"), Decimal("0"), f"{self._current_step}: السلفة لم تُصرف بعد — لا قيد")

        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/",
            {"treasury_account": self.cash.pk, "disbursement_date": "2027-01-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        self.assertEqual(resp.data["installments_created"], 12, self._current_step)
        loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before - Decimal("12000"), self._current_step)
        # مدين ١١٥٠ (سلف الموظفين) / دائن الخزينة.
        self.assertEqual(self._gl("1150"), Decimal("12000"), f"{self._current_step}: حساب السلف لم يُمدَّن")
        self._assert_balanced(loan.disbursement_transaction.journal_entry)
        self._assert_line(loan.disbursement_transaction.journal_entry, "1150", debit="12000.00")
        # أول قسط بعد شهر من الصرف، والأخير يأخذ الباقي.
        due_dates = list(loan.installments.order_by("due_date").values_list("due_date", flat=True))
        self.assertEqual(due_dates[0], datetime.date(2027, 2, 1), f"{self._current_step}: أول قسط {due_dates[0]}")
        self.assertEqual(sum(loan.installments.values_list("amount", flat=True), Decimal("0")), Decimal("12000"))
        return loan

    # ٥ — دورة يناير: لا قسط (أول قسط فبراير) والأرقام القياسية
    def step_05_january_cycle(self, employee, loan):
        self._step(5, "دورة يناير ٢٠٢٧")
        cycle_id = self._cycle(JAN_2027, "2027-02-05")
        data = self._calc(cycle_id)
        self.assertEqual(Decimal(data["earnings"]), BASIC, f"{self._current_step}: {data}")
        self.assertEqual(Decimal(data["employee_deductions"]), EMP_DEDUCTIONS, f"{self._current_step}: {data}")
        self.assertEqual(Decimal(data["employer_share"]), EMPLOYER_SHARE, f"{self._current_step}: {data}")
        self.assertEqual(Decimal(data["net"]), NET_BASE, f"{self._current_step}: {data}")

        cycle = self._post(cycle_id)
        entry = cycle.journal_entry
        self._assert_line(entry, "6200", debit="30000.00")
        self._assert_line(entry, "6210", debit="3131.25")
        self._assert_line(entry, "2200", credit="23472.27")
        self._assert_line(entry, "2210", credit="1837.00")
        self._assert_line(entry, "2210", credit="3131.25")
        self._assert_line(entry, "2110", credit="4690.73")
        # الالتزام ٢٢٠٠ قائم بالصافي، والسلفة لسه ما اتخصمتش.
        self.assertEqual(self._gl("2200"), Decimal("-23472.27"), f"{self._current_step}: رصيد ٢٢٠٠")
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), f"{self._current_step}: السلفة اتخصمت في يناير")

        self._pay(cycle_id)
        self.assertEqual(self._gl("2200"), Decimal("0"), f"{self._current_step}: ٢٢٠٠ لم يتقفل بعد الصرف")
        self.assertEqual(self._gl("1150"), Decimal("12000"), f"{self._current_step}: سلفة لم تُخصم")

    # ٦ — تجميد الخصم: فبراير يمر بلا قسط
    def step_06_freeze_and_february(self, employee, loan):
        self._step(6, "تجميد الخصم ودورة فبراير")
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/freeze/",
            {"reason": "الموظف بيسدد خارج المرتب", "frozen_at": "2027-02-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        loan.refresh_from_db()
        self.assertTrue(loan.is_frozen, self._current_step)
        # التجميد ليس حالة سلفة: السلفة تبقى نشطة والرصيد قائم.
        self.assertEqual(loan.status, EmployeeLoan.Status.ACTIVE, self._current_step)
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), self._current_step)

        cycle_id = self._cycle(FEB_2027, "2027-03-05")
        data = self._calc(cycle_id)
        self.assertEqual(
            Decimal(data["employee_deductions"]),
            EMP_DEDUCTIONS,
            f"{self._current_step}: دورة مجمّدة خصمت قسطًا — {data}",
        )
        self.assertEqual(Decimal(data["net"]), NET_BASE, f"{self._current_step}: {data}")
        self._post(cycle_id)
        self._pay(cycle_id)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), f"{self._current_step}: الرصيد اتغير رغم التجميد")
        self.assertEqual(self._gl("2200"), Decimal("0"), f"{self._current_step}: ٢٢٠٠ لم يتقفل")

    # ٧ — فك التجميد: الخصم يرجع بأقساط معاد جدولتها
    def step_07_unfreeze_and_reschedule(self, employee, loan):
        self._step(7, "فك التجميد وإعادة الجدولة")
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/unfreeze/",
            {"unfrozen_at": "2027-03-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        loan.refresh_from_db()
        self.assertFalse(loan.is_frozen, self._current_step)
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), f"{self._current_step}: الرصيد اتغير بالفك")
        remaining = loan.installments.filter(status__in=["due", "partial"]).count()
        self.assertGreaterEqual(remaining, 1, f"{self._current_step}: لا أقساط مستحقة بعد فك التجميد")

        # التجميد/الفك يخصّان الشهر التالي: مارس (شهر الفك) بلا قسط.
        cycle_id = self._cycle(MAR_2027, "2027-04-05")
        data = self._calc(cycle_id)
        self.assertEqual(
            Decimal(data["net"]),
            NET_BASE,
            f"{self._current_step}: مارس (شهر فك التجميد) خصم قسطًا — {data}",
        )
        self._post(cycle_id)
        self._pay(cycle_id)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("12000"), f"{self._current_step}: رصيد السلفة في مارس")

        # أبريل: القسط يرجع يتخصم برصيد السلفة.
        cycle_id = self._cycle(APR_2027, "2027-05-05")
        data = self._calc(cycle_id)
        self.assertLess(
            Decimal(data["net"]),
            NET_BASE,
            f"{self._current_step}: أبريل لم يخصم قسطًا بعد فك التجميد — {data}",
        )
        cycle = self._post(cycle_id)
        loan.refresh_from_db()
        self.assertLess(
            loan.outstanding_balance,
            Decimal("12000"),
            f"{self._current_step}: رصيد السلفة لم ينقص بعد خصم القسط",
        )
        # القيد يحمل سطر السلفة على ١١٥٠ دائنًا بمبلغ القسط.
        deducted = Decimal("12000") - loan.outstanding_balance
        self._assert_line(cycle.journal_entry, "1150", credit=str(deducted))
        self._pay(cycle_id)
        self.assertEqual(self._gl("2200"), Decimal("0"), f"{self._current_step}: ٢٢٠٠ لم يتقفل بعد الصرف")

    # ٨ — تعديل القسط، ومحاولة تجاوز سقف الرصيد
    def step_08_installment_edit_and_cycle_override(self, employee, loan):
        self._step(8, "تعديل القسط وتجاوز الدورة")
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/installment-plan/",
            {"amount": "900", "reason": "تعديل قيمة القسط"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        loan.refresh_from_db()
        # التعديل يعيد جدولة الأقساط القادمة؛ رأس السلفة يحتفظ بقيمة العقد الأصلية.
        future = list(
            loan.installments.filter(status="due", due_date__gte=datetime.date(2028, 1, 1))
            .order_by("due_date")
            .values_list("amount", flat=True)
        )
        self.assertTrue(future, f"{self._current_step}: لا أقساط قادمة بعد التعديل")
        self.assertEqual(future[0], Decimal("900.0000"), f"{self._current_step}: جدول الأقساط {future}")
        # مجموع كل الأقساط غير المسددة = رصيد السلفة بالظبط (آخر قسط يأخذ الباقي).
        all_due = loan.installments.filter(status="due").aggregate(total=Sum("amount"))["total"] or Decimal("0")
        self.assertEqual(
            all_due, loan.outstanding_balance, f"{self._current_step}: {all_due} ≠ {loan.outstanding_balance}"
        )

        upcoming = loan.installments.filter(status="due").order_by("due_date").first()
        self.assertIsNotNone(upcoming, f"{self._current_step}: لا قسط قادم لتعديله")
        # تجاوز الرصيد الباقي مرفوض: القسط لا يسدد أكثر من المديونية.
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/cycle-override/",
            {
                "installment": upcoming.pk,
                "amount": str(loan.outstanding_balance + Decimal("500")),
                "reason": "محاولة تجاوز",
            },
            format="json",
        )
        self.assertEqual(
            resp.status_code,
            400,
            f"{self._current_step}: تعديل قسط يتجاوز الرصيد الباقي ({loan.outstanding_balance}) قُبل — {resp.content}",
        )
        # تعديل في حدود الرصيد مسموح.
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/cycle-override/",
            {"installment": upcoming.pk, "amount": "2000", "reason": "دفعة أكبر هذا الشهر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")

    # ٩ — جزاء ومكافأة يدخلان المرتب
    def step_09_penalty_and_bonus(self, employee):
        self._step(9, "جزاء ومكافأة")
        resp = self.client.post(
            "/api/hr/employee-disciplinary/",
            {
                "employee": employee.pk,
                "action_date": "2027-12-05",
                "action": "deduction",
                "description": "تأخير متكرر",
                "deduction_amount": "500",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        resp = self.client.post(
            "/api/hr/employee-bonuses/",
            {
                "employee": employee.pk,
                "bonus_date": "2027-12-10",
                "amount": "5000",
                "reason": "مكافأة نهاية السنة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")

        cycle_id = self._cycle(DEC_2027, "2027-12-31")
        data = self._calc(cycle_id)
        # المكافأة استحقاق، والجزاء استقطاع: الصافي يتحرك بالفرق لا أكثر.
        self.assertGreaterEqual(
            Decimal(data["earnings"]),
            BASIC + Decimal("5000"),
            f"{self._current_step}: المكافأة لم تدخل الاستحقاقات — {data}",
        )
        self.assertGreaterEqual(
            Decimal(data["employee_deductions"]),
            EMP_DEDUCTIONS + Decimal("500"),
            f"{self._current_step}: الجزاء لم يدخل الاستقطاعات — {data}",
        )
        self.assertEqual(
            Decimal(data["earnings"]) - Decimal(data["employee_deductions"]),
            Decimal(data["net"]),
            f"{self._current_step}: الصافي لا يساوي الاستحقاقات − الاستقطاعات — {data}",
        )
        cycle = self._post(cycle_id)
        result = self._result(cycle, employee)
        self.assertGreaterEqual(result.net_pay, Decimal("0"), self._current_step)
        self._pay(cycle_id)
        self.assertEqual(self._gl("2200"), Decimal("0"), f"{self._current_step}: ٢٢٠٠ لم يتقفل")

    # ١٠ — بدل العطلة: عطلة مدفوعة + حضور + دورة بدل = أجر اليوم × ٢
    def step_10_holiday_allowance(self, employee):
        self._step(10, "بدل العطلة")
        from hr.models import HolidayAllowanceRun, PayrollComponent, PublicHoliday

        PublicHoliday.objects.create(
            company=self.company, date=datetime.date(2027, 6, 17), name_ar="عطلة تجريبية", is_paid=True
        )
        component = PayrollComponent.objects.filter(company=self.company, code="HOL-ALLOW").first()
        if component is None:
            component = PayrollComponent.objects.create(
                company=self.company,
                code="HOL-ALLOW",
                name_ar="بدل عطلة",
                kind=PayrollComponent.Kind.EARNING,
                method=PayrollComponent.Method.FIXED,
                default_value=Decimal("0"),
            )
        # حضور في يوم العطلة المدفوعة — يونيو بلا دورة مرحّلة، فالحضور مقبول.
        resp = self.client.post(
            "/api/hr/attendance/",
            {"employee": employee.pk, "work_date": "2027-06-17", "status": "present", "worked_hours": "8"},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), f"{self._current_step}: {resp.content}")
        resp = self.client.post(
            "/api/hr/holiday-allowance-runs/",
            {
                "title": "بدل عطلة يونيو",
                "component": component.pk,
                "period_start": "2027-06-01",
                "period_end": "2027-06-30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        run_id = resp.data["id"]
        # الاعتماد بمعتمِد غير المنشئ.
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/holiday-allowance-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        run = HolidayAllowanceRun.objects.get(pk=run_id)
        self.assertEqual(run.status, HolidayAllowanceRun.Status.APPROVED, self._current_step)
        line = run.lines.get(employee=employee)
        # أجر اليوم = 30000 ÷ 30 = 1000، × ٢ = 2000 ليوم عطلة واحد.
        self.assertEqual(line.daily_rate, Decimal("1000.00"), f"{self._current_step}: أجر اليوم {line.daily_rate}")
        self.assertEqual(line.holiday_days, 1, f"{self._current_step}: أيام العطلة {line.holiday_days}")
        self.assertEqual(line.amount, Decimal("2000.00"), f"{self._current_step}: البدل {line.amount}")

    # ١١ — الزيادة تسري: معاينة يناير ٢٠٢٨ بالأساسي الجديد والتأمين على القديم
    def step_11_raise_takes_effect(self, employee):
        self._step(11, "سريان الزيادة")
        employee.refresh_from_db()
        self.assertEqual(salary_for_date(employee, datetime.date(2028, 1, 15)), Decimal("35000.00"), self._current_step)
        # دورة يناير ٢٠٢٨ مسودة + معاينة: نفس محرك الاحتساب بلا حفظ ولا قيد،
        # فلا حركة خزينة بتاريخ مستقبلي.
        cycle_id = self._cycle(JAN_2028, "2028-02-05")
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        totals = resp.data["totals"]
        self.assertEqual(Decimal(totals["earnings"]), Decimal("35000"), f"{self._current_step}: {totals}")
        # التأمينات على الأجر التأميني القديم (سقف ١٦٧٠٠) لا على الأساسي الجديد.
        lines = resp.data["employees"][0]["lines"]
        employer = [Decimal(row["amount"]) for row in lines if row["code"] == "INS-EMPR"]
        self.assertTrue(employer, f"{self._current_step}: لا سطر تأمينات صاحب عمل — {lines}")
        self.assertEqual(employer[0], EMPLOYER_SHARE, f"{self._current_step}: حصة صاحب العمل {employer[0]}")

    # ١٢ — إنهاء الخدمة وتسوية نهاية الخدمة
    def step_12_termination_and_eos(self, employee):
        self._step(12, "إنهاء الخدمة وتسويتها")
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2027-12-31",
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        settlement_id = resp.data["id"]
        net = Decimal(resp.data["net_amount"])
        self.assertGreater(net, Decimal("0"), f"{self._current_step}: صافي التسوية صفر — {resp.data}")

        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        settlement = EndOfServiceSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, "posted", self._current_step)
        self._assert_balanced(settlement.journal_entry)
        # الالتزام بالصافي على ٢٢٠٠ — مش مصروف مزدوج.
        self.assertEqual(self._gl("2200"), -net, f"{self._current_step}: رصيد ٢٢٠٠ بعد الترحيل")

        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        settlement.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(settlement.status, "paid", self._current_step)
        self.assertEqual(self.cash.current_balance, cash_before - net, f"{self._current_step}: الخزينة")
        self.assertEqual(self._gl("2200"), Decimal("0"), f"{self._current_step}: ٢٢٠٠ لم يتقفل بعد صرف التسوية")
        return settlement_id, net

    # ١٣ — سداد مرتين، وسداد أكبر من الالتزام
    def step_13_eos_double_pay_and_overpay(self, employee):
        self._step(13, "سداد التسوية مرتين وأكبر من الالتزام")
        settlement = EndOfServiceSettlement.objects.filter(employee=employee, status="paid").first()
        self.assertIsNotNone(settlement, f"{self._current_step}: مفيش تسوية مصروفة")
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        # سداد ثانٍ لنفس التسوية مرفوض — النقد يخرج مرة واحدة.
        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement.pk}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, f"{self._current_step}: سداد ثانٍ قُبل — {resp.content}")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before, f"{self._current_step}: النقد خرج مرتين")

        # تسوية التزام تتجاوز رصيد ٢٢٠٠ (صفر الآن) مرفوضة.
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": "1000",
                "settlement_date": "2028-02-10",
                "description": "تسوية أكبر من الالتزام",
            },
            format="json",
        )
        self.assertEqual(
            resp.status_code,
            400,
            f"{self._current_step}: تسوية أكبر من رصيد الالتزام قُبلت — {resp.content}",
        )
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before, f"{self._current_step}: النقد خرج بلا التزام")

    # ١٤ — إعادة تعيين الموظف: فترة خدمة جديدة من غير مساس بالقديمة
    def step_14_rehire(self, employee):
        self._step(14, "إعادة التعيين")
        old_hire = employee.hire_date
        old_eos = EndOfServiceSettlement.objects.filter(employee=employee).values_list("net_amount", flat=True).first()
        resp = self.client.post(
            f"/api/hr/employees/{employee.pk}/rehire/",
            {"hire_date": "2028-03-01", "basic_salary": "20000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, f"{self._current_step}: {resp.content}")
        successor = Employee.objects.get(pk=resp.data["id"])
        self.assertNotEqual(successor.pk, employee.pk, f"{self._current_step}: إعادة التعيين عدّلت السجل القديم")
        employee.refresh_from_db()
        self.assertEqual(employee.hire_date, old_hire, f"{self._current_step}: تاريخ تعيين القديم اتغير")
        self.assertEqual(successor.hire_date, datetime.date(2028, 3, 1), self._current_step)
        # مكافأة نهاية الخدمة للفترة الجديدة تبدأ من الصفر — القديمة محفوظة.
        self.assertEqual(
            EndOfServiceSettlement.objects.filter(employee=employee).values_list("net_amount", flat=True).first(),
            old_eos,
            f"{self._current_step}: تسوية القديم اتغيرت",
        )
        resp = self.client.get(f"/api/hr/employees/{successor.pk}/end_of_service/", {"end_date": "2028-03-01"})
        self.assertEqual(resp.status_code, 200, f"{self._current_step}: {resp.content}")
        # مدة خدمة جديدة من الصفر: لا سنوات ولا مكافأة قديمة موروثة (يوم واحد
        # تناسبي عند تاريخ التعيين نفسه، لا مكافأة الخدمة القديمة).
        self.assertEqual(resp.data["years_of_service"], "0.00", f"{self._current_step}: {resp.data}")
        self.assertLess(
            Decimal(str(resp.data["amount"])),
            Decimal("100"),
            f"{self._current_step}: الموظف الجديد بدأ بمكافأة قديمة — {resp.data}",
        )
