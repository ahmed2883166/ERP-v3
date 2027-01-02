"""اختبارات واجهة بنود المرتب (شاشة الاستحقاقات والاستقطاعات):

- قائمة البنود تعرض البنود القانونية الثلاثة المبذورة ومربوطة بحساباتها.
- إضافة بند يدوي وتعديله، والحساب المحاسبي إجباري بحسب نوع البند.
- كود مكرر مرفوض.
- البنود المرتبطة بالنظام: الكود والنوع وطريقة الحساب مقفلة، والاسم
  والقيمة والحساب قابلة للتعديل — حتى لا يتغير حساب المرتب بصمت.
- تعديل الحساب يسري على الدورات الجديدة ولا يغيّر قيدًا مرحّلًا.
- بند مسند لموظف لا يُحذف.
- حدود الشركة والصلاحيات.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from accounting.services import get_account, get_or_create_account
from hr.models import EmployeeComponent, PayrollComponent
from hr.tests import HrTestBase, make_company, make_user

FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


class PayrollComponentApiTests(HrTestBase):
    url = "/api/hr/payroll-components/"

    def _accounts(self):
        return {
            "expense": get_account(self.company, "6200"),
            "employer_expense": get_account(self.company, "6210"),
            "payable": get_account(self.company, "2200"),
            "tax_payable": get_account(self.company, "2110"),
            "insurance_payable": get_account(self.company, "2210"),
        }

    def _component(self, code="TRANSPORT", **overrides):
        accounts = self._accounts()
        data = {
            "company": self.company,
            "code": code,
            "name_ar": "بدل انتقال",
            "kind": PayrollComponent.Kind.EARNING,
            "method": PayrollComponent.Method.FIXED,
            "default_value": Decimal("750"),
            "expense_account": accounts["expense"],
        }
        data.update(overrides)
        return PayrollComponent.objects.create(**data)

    def _seeded(self, code):
        return PayrollComponent.objects.get(company=self.company, code=code)

    # ---------- القائمة ----------

    def test_list_shows_seeded_statutory_components(self):
        resp = self.client.get(self.url, {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["code"]: row for row in resp.data["results"]}
        # + نوعا المكافأة المبذوران (أداء وعيد) — قرار الشاشة الجديدة؛
        # البنود القانونية الثلاثة ما زالت تُؤكَّد بنفس القوة.
        # + البنود القياسية التلاتة (إضافي/علاوة/بدل عطلات) اللي أحمد طلبها
        # لكل شركة جديدة بكشف منفصل (٨:١١ م) — البنود القانونية زي ما هي.
        self.assertEqual(
            set(rows),
            {
                "TAX",
                "INS-EMP",
                "INS-EMPR",
                "BONUS-PERF",
                "BONUS-EID",
                "OVERTIME",
                "ALLOWANCE",
                "HOLIDAY-ALLOW",
            },
        )
        # التلاتة الجديدة استحقاق وبكشف منفصل، مش سطر شهري في المرتب.
        for code in ("OVERTIME", "ALLOWANCE", "HOLIDAY-ALLOW"):
            self.assertEqual(rows[code]["kind"], "earning", code)
            self.assertEqual(rows[code]["payout_mode"], "separate", code)
        self.assertEqual(rows["INS-EMP"]["kind"], "deduction")
        self.assertEqual(rows["INS-EMP"]["method"], "employee_insurance")
        self.assertEqual(rows["INS-EMPR"]["kind"], "employer_share")
        self.assertEqual(rows["INS-EMPR"]["method"], "employer_insurance")
        self.assertEqual(rows["TAX"]["method"], "progressive_tax")
        self.assertTrue(rows["TAX"]["is_active"])

    def test_seeded_components_are_linked_to_their_accounts(self):
        # البنود الثلاثة الموجودة ليست بلا حساب: كل بند على الحساب
        # المحاسبي الصحيح له من دليل الحسابات.
        accounts = self._accounts()
        tax = self._seeded("TAX")
        self.assertEqual(tax.payable_account_id, accounts["tax_payable"].pk)
        employee_insurance = self._seeded("INS-EMP")
        self.assertEqual(employee_insurance.payable_account_id, accounts["insurance_payable"].pk)
        employer_insurance = self._seeded("INS-EMPR")
        self.assertEqual(employer_insurance.expense_account_id, accounts["employer_expense"].pk)
        self.assertEqual(employer_insurance.payable_account_id, accounts["insurance_payable"].pk)

    def test_list_is_scoped_to_the_user_company(self):
        other_company, _branch, _admin, _roles = make_company(username="admin-b")
        PayrollComponent.objects.create(
            company=other_company,
            code="OTHER",
            name_ar="بند شركة أخرى",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(other_company, "6200"),
        )
        resp = self.client.get(self.url, {"company": other_company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = {row["code"] for row in resp.data["results"]}
        self.assertNotIn("OTHER", codes)
        self.assertEqual(
            codes,
            {
                "TAX",
                "INS-EMP",
                "INS-EMPR",
                "BONUS-PERF",
                "BONUS-EID",
                "OVERTIME",
                "ALLOWANCE",
                "HOLIDAY-ALLOW",
            },
        )

    # ---------- الإضافة ----------

    def test_create_manual_earning_component_with_account(self):
        accounts = self._accounts()
        resp = self.client.post(
            self.url,
            {
                "code": "TRANSPORT",
                "name_ar": "بدل انتقال",
                "kind": "earning",
                "method": "fixed",
                "default_value": "750.0000",
                # إعفاء بسند مكتوب (م ١٣) — العلامة وحدها لا تعفي.
                "affects_taxable_base": False,
                "tax_exemption_reference": "م ١٣ — بدل انتقال بمستندات",
                "is_active": True,
                "expense_account": accounts["expense"].pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["code"], "TRANSPORT")
        self.assertEqual(resp.data["company"], self.company.pk)
        self.assertEqual(resp.data["expense_account"], accounts["expense"].pk)
        component = PayrollComponent.objects.get(company=self.company, code="TRANSPORT")
        self.assertEqual(component.name_ar, "بدل انتقال")
        self.assertEqual(component.default_value, Decimal("750.0000"))
        self.assertTrue(component.is_active)

        listing = self.client.get(self.url, {"company": self.company.pk})
        codes = {row["code"] for row in listing.data["results"]}
        self.assertIn("TRANSPORT", codes)

    def test_create_deduction_requires_liability_account(self):
        resp = self.client.post(
            self.url,
            {
                "code": "LATE",
                "name_ar": "خصم تأخير",
                "kind": "deduction",
                "method": "fixed",
                "default_value": "50",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payable_account", resp.data)
        self.assertFalse(PayrollComponent.objects.filter(company=self.company, code="LATE").exists())

    def test_create_earning_requires_expense_account(self):
        resp = self.client.post(
            self.url,
            {
                "code": "BONUS",
                "name_ar": "مكافأة",
                "kind": "earning",
                "method": "fixed",
                "default_value": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("expense_account", resp.data)

    def test_create_employer_share_requires_both_accounts(self):
        accounts = self._accounts()
        base = {
            "code": "GOSI",
            "name_ar": "حصة صاحب العمل",
            "kind": "employer_share",
            "method": "fixed",
            "default_value": "0",
        }
        missing_both = self.client.post(self.url, base, format="json")
        self.assertEqual(missing_both.status_code, 400, missing_both.content)
        self.assertIn("expense_account", missing_both.data)
        self.assertIn("payable_account", missing_both.data)

        only_expense = self.client.post(
            self.url,
            {**base, "expense_account": accounts["employer_expense"].pk},
            format="json",
        )
        self.assertEqual(only_expense.status_code, 400, only_expense.content)
        self.assertIn("payable_account", only_expense.data)

        complete = self.client.post(
            self.url,
            {
                **base,
                "expense_account": accounts["employer_expense"].pk,
                "payable_account": accounts["insurance_payable"].pk,
            },
            format="json",
        )
        self.assertEqual(complete.status_code, 201, complete.content)

    def test_company_field_is_read_only_in_payload(self):
        other_company, _branch, _admin, _roles = make_company(username="admin-b")
        resp = self.client.post(
            self.url,
            {
                "company": other_company.pk,
                "code": "HIJACK",
                "name_ar": "بند",
                "kind": "earning",
                "method": "fixed",
                "default_value": "1",
                "expense_account": get_account(self.company, "6200").pk,
            },
            format="json",
        )
        # شركة البند تأتي من جلسة المستخدم لا من الحمولة: إرسال company مرفوض.
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("company", resp.data)
        self.assertFalse(PayrollComponent.objects.filter(company=other_company, code="HIJACK").exists())

    def test_account_from_another_company_rejected(self):
        other_company, _branch, _admin, _roles = make_company(username="admin-b")
        foreign_account = get_account(other_company, "6200")
        resp = self.client.post(
            self.url,
            {
                "code": "FOREIGN",
                "name_ar": "بند بحساب شركة أخرى",
                "kind": "earning",
                "method": "fixed",
                "default_value": "0",
                "expense_account": foreign_account.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PayrollComponent.objects.filter(company=self.company, code="FOREIGN").exists())

    def test_duplicate_code_rejected(self):
        resp = self.client.post(
            self.url,
            {
                "code": "TAX",
                "name_ar": "ضريبة مكررة",
                "kind": "deduction",
                "method": "fixed",
                "default_value": "0",
                "payable_account": self._accounts()["tax_payable"].pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # خطأ القيد الفريد يصل من full_clean تحت __all__ (أو تحت code).
        self.assertTrue("code" in resp.data or "__all__" in resp.data, resp.data)
        self.assertEqual(PayrollComponent.objects.filter(company=self.company, code="TAX").count(), 1)

    def test_create_requires_hr_create_permission(self):
        viewer = make_user(self.company, self.branch, "viewer-only", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(
            self.url,
            {
                "code": "VIEWER-TRY",
                "name_ar": "محاولة",
                "kind": "earning",
                "method": "fixed",
                "default_value": "0",
                "expense_account": get_account(self.company, "6200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(PayrollComponent.objects.filter(company=self.company, code="VIEWER-TRY").exists())

    # ---------- التعديل ----------

    def test_update_manual_component_name_and_method(self):
        component = self._component()
        accounts = self._accounts()
        resp = self.client.patch(
            f"{self.url}{component.pk}/",
            {
                "name_ar": "بدل مواصلات",
                "method": "percent_basic",
                "default_value": "10",
                "expense_account": accounts["expense"].pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        component.refresh_from_db()
        self.assertEqual(component.name_ar, "بدل مواصلات")
        self.assertEqual(component.method, PayrollComponent.Method.PERCENT_BASIC)
        self.assertEqual(component.default_value, Decimal("10"))

    def test_system_component_name_and_account_editable(self):
        component = self._seeded("INS-EMP")
        new_account = get_or_create_account(self.company, "2120")
        resp = self.client.patch(
            f"{self.url}{component.pk}/",
            {"name_ar": "تأمينات اجتماعية — حصة الموظف", "payable_account": new_account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        component.refresh_from_db()
        self.assertEqual(component.name_ar, "تأمينات اجتماعية — حصة الموظف")
        self.assertEqual(component.payable_account_id, new_account.pk)

    def test_system_component_method_is_locked(self):
        component = self._seeded("INS-EMP")
        resp = self.client.patch(
            f"{self.url}{component.pk}/",
            {"method": "fixed"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("method", resp.data)
        component.refresh_from_db()
        self.assertEqual(component.method, PayrollComponent.Method.EMPLOYEE_INSURANCE)

    def test_system_component_kind_is_locked(self):
        component = self._seeded("INS-EMPR")
        resp = self.client.patch(
            f"{self.url}{component.pk}/",
            {"kind": "earning"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("kind", resp.data)
        component.refresh_from_db()
        self.assertEqual(component.kind, PayrollComponent.Kind.EMPLOYER_SHARE)

    def test_system_component_code_is_locked(self):
        component = self._seeded("TAX")
        resp = self.client.patch(
            f"{self.url}{component.pk}/",
            {"code": "TAX-2"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("code", resp.data)
        component.refresh_from_db()
        self.assertEqual(component.code, "TAX")

    # ---------- أثر تغيير الحساب على القيود ----------

    def test_account_change_applies_to_new_cycles_not_posted_ones(self):
        self._employee()
        first_cycle = self._cycle()
        posted = self._run_cycle_to(first_cycle, "posted")
        entry = posted.journal_entry
        accounts = self._accounts()
        tax_line = entry.lines.get(account=accounts["tax_payable"])
        self.assertEqual(tax_line.credit, Decimal("4690.73"))

        # تغيير حساب بند الضريبة بعد الترحيل: القيد المرحّل لا يتغير.
        new_account = get_or_create_account(self.company, "2130")
        tax = self._seeded("TAX")
        resp = self.client.patch(
            f"{self.url}{tax.pk}/",
            {"payable_account": new_account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry.refresh_from_db()
        self.assertTrue(entry.lines.filter(account=accounts["tax_payable"]).exists())
        self.assertFalse(entry.lines.filter(account=new_account).exists())

        # والدورة التالية ترحّل على الحساب الجديد.
        second_cycle = self._cycle(period=FEB_2027)
        second = self._run_cycle_to(second_cycle, "posted")
        self.assertTrue(second.journal_entry.lines.filter(account=new_account).exists())
        self.assertFalse(second.journal_entry.lines.filter(account=accounts["tax_payable"]).exists())

    # ---------- الحذف ----------

    def test_delete_unused_component(self):
        component = self._component()
        resp = self.client.delete(f"{self.url}{component.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(PayrollComponent.objects.filter(pk=component.pk).exists())

    def test_delete_component_assigned_to_employee_rejected(self):
        employee = self._employee()
        component = self._seeded("INS-EMP")
        self.assertTrue(EmployeeComponent.objects.filter(employee=employee, component=component).exists())
        resp = self.client.delete(f"{self.url}{component.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(PayrollComponent.objects.filter(pk=component.pk).exists())

    # ---------- بقاء حساب المرتب كما هو ----------

    def test_payroll_calculation_still_uses_seeded_components(self):
        # تعديل اسم/حساب بند نظامي من الشاشة لا يغيّر أرقام الدورة:
        # تأمين موظف 1837.00، تأمين صاحب عمل 3131.25، ضريبة 4690.73.
        component = self._seeded("INS-EMP")
        self.client.patch(
            f"{self.url}{component.pk}/",
            {"name_ar": "تأمين الموظف"},
            format="json",
        )
        self._employee()
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{self._cycle()}/calculate/",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["employee_deductions"], "6527.73")
        self.assertEqual(resp.data["employer_share"], "3131.25")
        self.assertEqual(resp.data["net"], "23472.27")
