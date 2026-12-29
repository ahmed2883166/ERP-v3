"""التعارض في قرار العلاوة يستثني الموظف ولا يوقف القرار كله (قرار أحمد ٢٤/١٢).

- موظف عنده تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار: يُستثنى بالاسم
  والسبب، ويُمضى الباقي.
- لو كل الموظفين متعارضين: هنا فقط يُرفض القرار كله برسالة واضحة.
- الاستثناء محفوظ (SalaryIncreaseSkip) فيظهر بعد إعادة تحميل الصفحة،
  ويسجّل في التدقيق بأسماء من استُثني.
- المعاينة تظل تعرض المتعارضين وتقول إنهم سيُستثنون.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from hr.models import (
    Employee,
    EmployeeComponent,
    EmployeeSalaryHistory,
    PayrollComponent,
    SalaryIncreaseDecision,
    SalaryIncreaseSkip,
)
from hr.services import apply_salary_increase, assign_default_components, preview_salary_increase
from hr.tests import make_company, make_user

EFFECTIVE = datetime.date(2026, 12, 1)
# تاريخ سريان أحدث من شهر القرار — هذا هو التعارض الذي كان يوقف القرار كله.
LATER = datetime.date(2027, 3, 1)


def make_employee(company, branch, code, name, contract_type="permanent", basic="10000"):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=name,
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal(basic),
        contract_type=contract_type,
        currency=company.currency,
    )
    assign_default_components(employee)
    return employee


class AllowanceSkipConflictsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_allowance_skip", "hr", cls.roles)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.first = make_employee(self.company, self.branch, "SK-1", "أحمد محمود السيد")
        self.second = make_employee(self.company, self.branch, "SK-2", "منى إبراهيم عبد الله")
        self.conflicting = make_employee(self.company, self.branch, "SK-3", "طارق فتحي حسن")

    def _decision(self, **kwargs):
        body = dict(
            company=self.company,
            title="علاوة ديسمبر",
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("500"),
            # نطاق «قائمة موظفين» بالثلاثة: القرار يخص هؤلاء وحدهم، فيسري على
            # مستخدم محدود بفرع. «كل الموظفين» مستند شركة يعتمده حامل صلاحية
            # كل الفروع، فلا يُطبَّق من مستخدم فرع (services.py:6004).
            scope=SalaryIncreaseDecision.Scope.LIST,
            effective_year=EFFECTIVE.year,
            effective_month=EFFECTIVE.month,
            status=SalaryIncreaseDecision.Status.APPROVED,
        )
        body.update(kwargs)
        decision = SalaryIncreaseDecision.objects.create(**body)
        decision.employees.add(self.first, self.second, self.conflicting)
        return decision

    def _give_conflict(self, employee, effective=LATER):
        """تغيير راتب بسريان لاحق — سبب الاستثناء الوحيد في القرار."""
        return EmployeeSalaryHistory.objects.create(
            employee=employee,
            effective_date=effective,
            previous_salary=employee.basic_salary,
            new_salary=employee.basic_salary + Decimal("1000"),
            change_type=EmployeeSalaryHistory.ChangeType.ADJUSTMENT,
            reason="ترقية لاحقة",
        )

    # 1
    def test_one_conflict_does_not_stop_the_whole_decision(self):
        self._give_conflict(self.conflicting)

        decision = self._decision()
        apply_salary_increase(decision.pk, actor=self.hr)

        decision.refresh_from_db()
        self.assertEqual(decision.status, SalaryIncreaseDecision.Status.APPLIED)
        # الاثنان الآخران طُبّقا: سطر وسجل راتب بالتاريخ الصحيح.
        self.assertEqual(set(decision.lines.values_list("employee__code", flat=True)), {"SK-1", "SK-2"})
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.first.basic_salary, Decimal("10500.00"))
        self.assertEqual(self.second.basic_salary, Decimal("10500.00"))
        self.assertTrue(EmployeeSalaryHistory.objects.filter(employee=self.first, effective_date=EFFECTIVE).exists())

    # 2
    def test_conflicting_employee_is_untouched_and_keeps_his_own_later_change(self):
        later = self._give_conflict(self.conflicting)

        decision = self._decision()
        apply_salary_increase(decision.pk, actor=self.hr)

        self.conflicting.refresh_from_db()
        self.assertEqual(self.conflicting.basic_salary, Decimal("10000.00"))
        self.assertFalse(
            EmployeeSalaryHistory.objects.filter(employee=self.conflicting, effective_date=EFFECTIVE).exists()
        )
        # تغييره اللاحق كما هو، لم يُلمس ولم يُلغَ.
        later.refresh_from_db()
        self.assertEqual(later.new_salary, Decimal("11000.00"))
        self.assertFalse(decision.lines.filter(employee=self.conflicting).exists())

    # 3
    def test_skip_is_persisted_with_name_and_reason(self):
        self._give_conflict(self.conflicting)

        decision = self._decision()
        apply_salary_increase(decision.pk, actor=self.hr)

        skip = SalaryIncreaseSkip.objects.get(decision=decision)
        self.assertEqual(skip.employee_id, self.conflicting.pk)
        self.assertEqual(skip.code, "SK-3")
        self.assertEqual(skip.name, "طارق فتحي حسن")
        self.assertIn("بسريان لاحق أو مساوٍ", skip.reason)

    # 4
    def test_all_conflicts_refuse_the_whole_decision(self):
        self._give_conflict(self.first)
        self._give_conflict(self.second)
        self._give_conflict(self.conflicting)

        decision = self._decision()
        with self.assertRaises(ValidationError) as raised:
            apply_salary_increase(decision.pk, actor=self.hr)

        message = "؛ ".join(raised.exception.messages)
        self.assertIn("كل موظفي القرار (3)", message)
        self.assertIn("SK-1", message)
        decision.refresh_from_db()
        # لا شيء كُتب: القرار ما زال معتمدًا، بلا أسطر وبلا استثناءات.
        self.assertEqual(decision.status, SalaryIncreaseDecision.Status.APPROVED)
        self.assertFalse(decision.lines.exists())
        self.assertFalse(SalaryIncreaseSkip.objects.filter(decision=decision).exists())
        self.assertFalse(EmployeeSalaryHistory.objects.filter(effective_date=EFFECTIVE).exists())

    # 5
    def test_standalone_mode_skips_the_conflicting_employee(self):
        self._give_conflict(self.conflicting)

        decision = self._decision(
            apply_mode=SalaryIncreaseDecision.ApplyMode.STANDALONE,
            component_name="علاوة غلاء معيشة",
        )
        apply_salary_increase(decision.pk, actor=self.hr)

        # اسم سطر الاستحقاق = عنوان القرار (قرار أحمد ٢٨/١٢).
        component = PayrollComponent.objects.get(company=self.company, name_ar="علاوة ديسمبر")
        self.assertTrue(EmployeeComponent.objects.filter(employee=self.first, component=component).exists())
        self.assertTrue(EmployeeComponent.objects.filter(employee=self.second, component=component).exists())
        self.assertFalse(EmployeeComponent.objects.filter(employee=self.conflicting, component=component).exists())
        self.assertEqual(SalaryIncreaseSkip.objects.get(decision=decision).code, "SK-3")

    # 6
    def test_preview_lists_the_conflict_and_says_it_will_be_skipped(self):
        self._give_conflict(self.conflicting)

        preview = preview_salary_increase(
            self.company,
            scope=SalaryIncreaseDecision.Scope.ALL,
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("500"),
            effective_year=EFFECTIVE.year,
            effective_month=EFFECTIVE.month,
            contract_type="",
        )

        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["appliable"], 2)
        self.assertEqual(preview["blocked"], 1)
        self.assertEqual(preview["total"], 3)
        self.assertEqual([b["code"] for b in preview["blockers"]], ["SK-3"])
        self.assertIn("سيُستثنى", preview["blockers"][0]["message"])

    # 9
    def test_preview_rows_exclude_the_blocked_employee_and_totals_match(self):
        """المتعارض لا صف له في «اللي هياخدوا»، والإجمالي مجموع صفوفه وحده.

        العيب الذي لقطه أحمد: صف المتعارض كان يُضاف للجدولين فيظهر المستبعد
        داخل «اللي هياخدوا» ويطلع الإجمالي أكبر من عدد الصفوف.
        """
        self._give_conflict(self.conflicting)

        preview = preview_salary_increase(
            self.company,
            scope=SalaryIncreaseDecision.Scope.ALL,
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("500"),
            effective_year=EFFECTIVE.year,
            effective_month=EFFECTIVE.month,
            contract_type="",
        )

        self.assertEqual([row["code"] for row in preview["rows"]], ["SK-1", "SK-2"])
        self.assertEqual(len(preview["rows"]), preview["count"])
        # الإجمالي = مجموع الصفوف المعروضة، لا كل من دخل النطاق.
        self.assertEqual(Decimal(preview["totals"]["increase"]), Decimal("1000"))
        self.assertEqual(Decimal(preview["totals"]["previous"]), Decimal("20000"))
        self.assertEqual(Decimal(preview["totals"]["new"]), Decimal("21000"))

    # 7
    def test_apply_endpoint_returns_applied_count_and_skipped_names(self):
        self._give_conflict(self.conflicting)
        decision = self._decision()

        response = self.client.post(f"/api/hr/salary-increase-decisions/{decision.pk}/apply/", {}, format="json")

        self.assertEqual(response.status_code, 200, response.data)
        body = response.json()
        self.assertEqual(len(body["lines"]), 2)
        self.assertEqual(len(body["skips"]), 1)
        self.assertEqual(body["skips"][0]["code"], "SK-3")
        self.assertEqual(body["skips"][0]["name"], "طارق فتحي حسن")
        self.assertIn("بسريان لاحق", body["skips"][0]["reason"])

    # 8
    def test_skips_survive_reload_and_audit_records_the_names(self):
        self._give_conflict(self.conflicting)
        decision = self._decision()
        self.client.post(f"/api/hr/salary-increase-decisions/{decision.pk}/apply/", {}, format="json")

        # إعادة تحميل الشاشة: القراءة العادية تحمل المستثنين بالاسم والسبب.
        detail = self.client.get(f"/api/hr/salary-increase-decisions/{decision.pk}/").json()
        self.assertEqual([s["code"] for s in detail["skips"]], ["SK-3"])

        entry = AuditLog.objects.filter(
            resource_type="salary_increase_decision", object_id=decision.pk, action="post"
        ).latest("id")
        self.assertEqual(entry.details["employees"], 2)
        self.assertEqual(entry.details["skipped"], 1)
        self.assertEqual(entry.details["skipped_names"], ["SK-3 طارق فتحي حسن"])
