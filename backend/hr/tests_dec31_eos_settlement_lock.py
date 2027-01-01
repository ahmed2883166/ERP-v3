"""تسويتا نهاية خدمة متزامنتان لا تُنشئان مستندين (١ يناير).

`create_eos_settlement` تفحص «توجد تسوية مسجلة؟» ثم تُنشئ. الفحص بلا قفل على
الموظف: طلبان متزامنان يعدّيان الفحص معًا فتُسجَّل تسويتان لنفس الموظف،
وبعدها أي صرف أو ترحيل يختار واحدة منهما عشوائيًا.
"""

import datetime
import importlib
from decimal import Decimal

from django.apps import apps as django_apps

from django.test import TransactionTestCase

from contracting.tests_concurrency import run_concurrent
from core.services import create_fiscal_year
from hr.models import Employee, EndOfServiceSettlement
from hr.services import assign_default_components, create_eos_settlement
from hr.tests import make_company

TERMINATION = datetime.date(2027, 1, 31)


class EosSettlementLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        # حزمة البلد تُبذر بترحيل؛ و`TransactionTestCase` تُفرّغ الجداول بعد
        # كل اختبار، فعلى قاعدة محفوظة (--keepdb) تختفي الحزمة ولا يعود
        # الترحيل يُنفَّذ. البذر مبني على get_or_create فلا يكرّر صفًا.
        importlib.import_module("countries.migrations.0002_seed_egypt_pack").seed(django_apps, None)
        self.company, self.branch, self.user, _roles = make_company()
        create_fiscal_year(self.company, 2027)
        self.employee = Employee.objects.create(
            company=self.company,
            code="EOS-1",
            full_name_ar="موظف تسوية",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(self.employee)

    def test_two_concurrent_settlements_create_one_document(self):
        employee_id = self.employee.pk

        def settle():
            return create_eos_settlement(
                Employee.objects.get(pk=employee_id),
                termination_date=TERMINATION,
                unused_leave_days=0,
                actor=self.user,
                branch=self.branch,
            )

        results = run_concurrent(settle, count=2)
        rows = EndOfServiceSettlement.objects.filter(employee_id=employee_id).exclude(
            status=EndOfServiceSettlement.Status.REVERSED
        )
        self.assertEqual(rows.count(), 1, f"تسوية واحدة للموظف مهما تزامن الطلب — الفعلي {rows.count()}")
        outcomes = sorted(status for status, _ in results)
        self.assertEqual(outcomes, ["err", "ok"], f"واحد ينجح وواحد يُرفض: {results}")
        rejected = [value for status, value in results if status == "err"]
        self.assertIn("توجد تسوية", str(rejected[0]))
