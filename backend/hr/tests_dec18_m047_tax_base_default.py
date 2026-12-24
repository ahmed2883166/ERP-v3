"""بند M-047 (مراجعة 18/12) — «يؤثر في الوعاء الضريبي» افتراضه نعم للاستحقاق.

البند الذي يُضاف من الشاشة أو الـAPI بلا تحديد للعلم كان يأخذ «لا»، فيخرج
من وعاء ضريبة كسب العمل بصمت: تقل ضريبة الموظف شهريًا، ويظهر الفرق كله
عند التسوية السنوية. الآن كل استحقاق جديد خاضع للضريبة، وإعفاؤه قرار صريح
(إلغاء العلامة)، والاستقطاع وحصة صاحب العمل لا يدخلان وعاء الموظف.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from hr.models import EmployeeComponent, PayrollComponent, PayrollResult
from hr.tests import HrTestBase

COMPONENTS_URL = "/api/hr/payroll-components/"
# ضريبة الأساسي 30,000 لمؤمَّن (أجر تأمين 30,000) في يناير 2027 — الرقم
# المرجعي نفسه المستخدم في اختبارات البنود القائمة.
BASIC_ONLY_TAX = Decimal("4690.73")


class TaxBaseDefaultTests(HrTestBase):
    def _create_component(self, code, **overrides):
        body = {
            "code": code,
            "name_ar": "بدل سكن",
            "kind": "earning",
            "method": "fixed",
            "default_value": "5000",
            "expense_account": get_account(self.company, "6200").pk,
        }
        body.update(overrides)
        resp = self.client.post(COMPONENTS_URL, body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return PayrollComponent.objects.get(pk=resp.data["id"])

    def _assign(self, employee, component):
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("5000"),
            effective_from=datetime.date(2026, 1, 1),
            is_active=True,
        )

    # ---------- الافتراضي على مسار الشاشة والـAPI ----------

    def test_new_earning_component_is_taxable_when_flag_is_omitted(self):
        component = self._create_component("ALLOW-TAX")
        self.assertTrue(component.affects_taxable_base)

    def test_explicit_exemption_is_kept(self):
        # الإعفاء قرار بسند مكتوب (م ١٣) — مش تعطيل علامة فقط.
        component = self._create_component(
            "ALLOW-EXEMPT",
            affects_taxable_base=False,
            tax_exemption_reference="م ١٣ — بدل يقابل مصروفًا فعليًا بمستندات",
        )
        self.assertFalse(component.affects_taxable_base)

    def test_deduction_and_employer_share_never_taxable(self):
        # حساب مستحقات المرتبات (2200) مرفوض لبنود الاستقطاع بحارس صريح
        # (deduction_on_payroll_payable_confirmation_required) — التست هنا
        # عن الوعاء الضريبي لا عن الحساب، فيُستخدم حساب استقطاع صحيح.
        deduction = self._create_component(
            "DED-X",
            kind="deduction",
            method="fixed",
            payable_account=get_account(self.company, "1156").pk,
        )
        self.assertFalse(deduction.affects_taxable_base)
        employer = self._create_component(
            "EMPR-X",
            kind="employer_share",
            method="fixed",
            expense_account=get_account(self.company, "6210").pk,
            payable_account=get_account(self.company, "2210").pk,
        )
        self.assertFalse(employer.affects_taxable_base)

    # ---------- الأثر الفعلي في دورة المرتبات ----------

    def test_default_allowance_enters_taxable_base_and_exempt_one_does_not(self):
        taxable_component = self._create_component("ALLOW-TAX")
        exempt_component = self._create_component(
            "ALLOW-EXEMPT",
            affects_taxable_base=False,
            tax_exemption_reference="م ١٣ — بدل يقابل مصروفًا فعليًا بمستندات",
        )
        taxable_employee = self._employee(code="E101", basic="30000")
        exempt_employee = self._employee(code="E102", basic="30000")
        plain_employee = self._employee(code="E103", basic="30000")
        self._assign(taxable_employee, taxable_component)
        self._assign(exempt_employee, exempt_component)

        cycle_id = self._cycle()
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        def tax_of(employee):
            result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
            return result.lines.get(code_snapshot="TAX").amount, result

        taxable_tax, taxable_result = tax_of(taxable_employee)
        exempt_tax, exempt_result = tax_of(exempt_employee)
        plain_tax, plain_result = tax_of(plain_employee)

        # البدل نفسه في الحالتين: الإجمالي متساوٍ، والفرق في الضريبة وحدها.
        self.assertEqual(taxable_result.earnings_total, exempt_result.earnings_total)
        # البدل المعفى لا يغيّر ضريبة الأساسي، والخاضع يرفعها.
        self.assertEqual(exempt_tax, BASIC_ONLY_TAX)
        self.assertEqual(plain_tax, BASIC_ONLY_TAX)
        self.assertGreater(taxable_tax, exempt_tax)
        self.assertEqual(
            taxable_result.net_pay,
            exempt_result.net_pay - (taxable_tax - exempt_tax),
        )
