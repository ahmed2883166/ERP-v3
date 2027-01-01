"""تشغيلان متزامنان لترحيل مخصص الإجازات لا يُرحّلان المخصص مرتين (١ يناير).

`post_leave_provision` تحسب لكل موظف: الهدف − الرصيد المرحَّل، ثم تُرحّل
الفرق. بلا قفل على صفوف الموظفين، تشغيلان متزامنان يقرآن «المرحَّل = صفر»
معًا فيُرحّل كل منهما المخصص كاملًا: الالتزام يتضاعف والمصروف يتضاعف،
والتشغيل الثاني لم يكن يعلم بالأول.
"""

import datetime
import importlib
from decimal import Decimal

from django.apps import apps as django_apps
from django.test import TransactionTestCase, override_settings

from contracting.tests_concurrency import run_concurrent
from core.services import create_fiscal_year
from hr.models import Employee
from hr.services import (
    assign_default_components,
    employee_leave_provision,
    leave_provision_target,
    post_leave_provision,
)
from hr.tests import link_leave_provision_accounts, make_company

AS_OF = datetime.date(2027, 1, 31)


@override_settings(TEST_TODAY=AS_OF)
class LeaveProvisionLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        # حزمة البلد تُبذر بترحيل، و`TransactionTestCase` تُفرّغ الجداول بعد
        # كل اختبار — فتُبذر هنا (get_or_create، لا تكرار).
        importlib.import_module("countries.migrations.0002_seed_egypt_pack").seed(django_apps, None)
        self.company, self.branch, self.user, _roles = make_company()
        create_fiscal_year(self.company, 2027)
        link_leave_provision_accounts(self.company)
        self.employee = Employee.objects.create(
            company=self.company,
            code="LV-1",
            full_name_ar="موظف مخصص",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(self.employee)

    def test_two_concurrent_runs_post_the_provision_once(self):
        target = leave_provision_target(self.employee, AS_OF)
        self.assertGreater(target, Decimal("0"), "السيناريو يحتاج مخصصًا مستحقًا")

        results = run_concurrent(lambda: post_leave_provision(self.company, as_of=AS_OF, actor=self.user), count=2)

        errors = [err for status, err in results if status != "ok"]
        self.assertEqual(errors, [], f"التشغيلان ينتهيان بلا خطأ: {errors}")
        posted = employee_leave_provision(Employee.objects.get(pk=self.employee.pk))
        self.assertEqual(posted, target, f"المخصص المرحَّل = الهدف مرة واحدة — الفعلي {posted} والهدف {target}")
        entries = [value["entry_id"] for _status, value in results if value.get("entry_id")]
        self.assertEqual(len(entries), 1, f"قيد واحد فقط بين التشغيلين — الفعلي {len(entries)}")
