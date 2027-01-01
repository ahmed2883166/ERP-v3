"""بند LM-003 (مراجعة 18/12) — صلاحية hr:view لا ترى الراتب والرقم القومي والحساب البنكي.

شاشة المرتبات صلاحية مستقلة (hr:view_payroll، قرار 16/12)، لكن ملف الموظف
وتصدير القائمة كانا يحملان معهما أجر الموظف ورقمه القومي وحسابه البنكي
لمن يملك عرض الموظفين فقط. الآن هذه الحقول تُحذف من الاستجابة نفسها لغير
مشاهدي المرتبات، والتصدير يعمل بباقي الأعمدة، وأرقام الأجور المشتقة
(مكافأة نهاية الخدمة، الكشف السنوي، تغيير الراتب) تحتاج view_payroll.
"""

import io
import json
import datetime
from decimal import Decimal

from openpyxl import load_workbook

from hr.models import EmployeeContract
from hr.tests import HrTestBase, make_user

SENSITIVE = {"national_id", "basic_salary", "insurance_wage", "insurance_wage_warning", "bank_name", "bank_account"}


class PayrollFieldsHiddenTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-VIEW", basic="30000")
        # «مشاهدة فقط»: عرض في كل الموديولات بلا بيانات المرتبات.
        self.viewer = make_user(self.company, self.branch, "viewer-lm003", "viewer", self.roles)

    def _as_viewer(self):
        self.client.force_authenticate(user=self.viewer)

    def test_viewer_gets_the_employee_without_payroll_fields(self):
        self._as_viewer()
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(SENSITIVE & set(resp.data), set())
        # باقي الملف ظاهر: الإدارة والمسمى والفرع والحالة.
        self.assertEqual(resp.data["code"], "E-VIEW")
        self.assertEqual(resp.data["full_name_ar"], "موظف اختبار")
        self.assertIn("branch", resp.data)
        self.assertIn("hire_date", resp.data)

    def test_payroll_viewer_still_sees_the_fields(self):
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(SENSITIVE - set(resp.data), set())
        self.assertEqual(Decimal(resp.data["basic_salary"]), Decimal("30000.0000"))

    def test_list_hides_the_fields_too(self):
        self._as_viewer()
        resp = self.client.get("/api/hr/employees/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(item for item in resp.data["results"] if item["id"] == self.employee.pk)
        self.assertEqual(SENSITIVE & set(row), set())

    def test_export_keeps_working_without_the_salary_column(self):
        self._as_viewer()
        resp = self.client.get("/api/hr/employees/export/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        sheet = load_workbook(io.BytesIO(resp.content)).active
        headers = [cell.value for cell in sheet[1]]
        self.assertNotIn("الراتب الأساسي", headers)
        self.assertEqual(headers[1], "الاسم")
        self.assertEqual(sheet.max_row, 2)  # رأس + موظف واحد
        self.assertEqual(sheet.cell(row=2, column=1).value, "E-VIEW")

    def test_export_includes_the_salary_column_for_payroll_viewers(self):
        resp = self.client.get("/api/hr/employees/export/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        sheet = load_workbook(io.BytesIO(resp.content)).active
        self.assertIn("الراتب الأساسي", [cell.value for cell in sheet[1]])

    def test_contract_salary_hidden_from_viewer(self):
        EmployeeContract.objects.create(
            employee=self.employee,
            start_date=datetime.date(2026, 1, 1),
            salary=Decimal("30000"),
        )
        self._as_viewer()
        resp = self.client.get("/api/hr/employee-contracts/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertTrue(rows)
        self.assertNotIn("salary", rows[0])

    def test_viewer_cannot_change_salary(self):
        self._as_viewer()
        resp = self.client.post(
            f"/api/hr/employees/{self.employee.pk}/change_salary/",
            {"new_salary": "35000", "effective_date": "2027-01-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_viewer_cannot_read_eos_or_annual_ledger(self):
        self._as_viewer()
        eos = self.client.get(f"/api/hr/employees/{self.employee.pk}/end_of_service/")
        ledger = self.client.get(f"/api/hr/employees/{self.employee.pk}/annual-ledger/")
        self.assertEqual(eos.status_code, 403, eos.content)
        self.assertEqual(ledger.status_code, 403, ledger.content)

    def test_payroll_viewer_keeps_eos_and_ledger(self):
        eos = self.client.get(f"/api/hr/employees/{self.employee.pk}/end_of_service/")
        ledger = self.client.get(f"/api/hr/employees/{self.employee.pk}/annual-ledger/")
        self.assertEqual(eos.status_code, 200, eos.content)
        self.assertEqual(ledger.status_code, 200, ledger.content)


class PayrollPathsClosedTests(HrTestBase):
    """المسارات الأخرى التي كانت ترجّع أجرًا أو رقمًا قوميًا بصلاحية hr:view."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-PATH", basic="30000")
        self.viewer = make_user(self.company, self.branch, "viewer-paths", "viewer", self.roles)
        # دور بصلاحية تعديل الموظفين بلا مشاهدة المرتبات: يفترض ألا يكتب
        # الرقم القومي ولا الحساب البنكي ولا أجر التأمين.
        from permissions.models import Permission, Role, RolePermission
        from permissions.services import assign_role

        role = Role.objects.create(company=self.company, code="hr-edit-no-payroll", name_ar="محرر بلا مرتبات")
        for code in ("core:view", "hr:view", "hr:edit"):
            module_code, action = code.split(":")
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        self.editor = make_user(self.company, self.branch, "editor-no-payroll", "viewer", self.roles)
        assign_role(self.editor, role, self.company, self.branch)

    def _as(self, user):
        self.client.force_authenticate(user=user)

    def test_payroll_cycle_preview_needs_payroll_permission(self):
        self._employee(code="E-PREV", basic="10000", insured=False, insurance_wage="0")
        cycle_id = self._cycle()
        self._as(self.viewer)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self._as(self.user)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_salary_increase_preview_and_history_need_payroll_permission(self):
        # القرار يُنشأ فعلًا قبل الطلب: منذ م١٠ يرد المسار التفصيلي 404 لرقم
        # غير موجود، و404 لا يثبت أن صلاحية المرتبات مفروضة — بينما 403 على
        # قرار موجود يثبتها.
        from hr.models import SalaryIncreaseDecision

        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="قرار زيادة",
            increase_type="percent",
            value=Decimal("10"),
            effective_year=2027,
            effective_month=2,
            # نطاق غير «كل الموظفين»: get_queryset يستبعد قرارات ALL عن
            # المستخدم المقيّد بفرع، فيصير 404 ويضيع إثبات منع الصلاحية.
            scope=SalaryIncreaseDecision.Scope.LIST,
        )
        # get_queryset يشترط صلة بالفرع (إدارة/موظف/سطر)، وإلا فالقرار خارج
        # نطاق المستخدم المقيّد بفرع → 404 بدل إثبات منع الصلاحية.
        decision.employees.add(self.employee)
        self._as(self.viewer)
        preview = self.client.post(
            "/api/hr/salary-increase-decisions/preview/",
            {"scope": "all", "kind": "percent", "value": "10", "effective_date": "2027-02-01"},
            format="json",
        )
        history = self.client.get(f"/api/hr/salary-increase-decisions/{decision.pk}/history/")
        self.assertEqual(preview.status_code, 403, preview.content)
        self.assertEqual(history.status_code, 403, history.content)

    def test_audit_log_hides_salary_details_from_non_payroll_viewer(self):
        # إنشاء موظف من الشاشة يسجّل حدث تدقيق بتفاصيل الأجر.
        resp = self.client.post(
            "/api/hr/employees/",
            {
                "code": "E-AUDIT",
                "full_name_ar": "موظف تدقيق",
                "branch": self.branch.pk,
                "hire_date": "2026-01-01",
                "basic_salary": "12000",
                "insurance_wage": "12000",
                "currency": self.company.currency.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        self._as(self.user)
        admin_rows = self.client.get("/api/audit/logs/", {"resource_type": "employee"}).json()
        admin_details = [
            json.dumps(row["details"], ensure_ascii=False) for row in admin_rows["results"] if row["details"]
        ]
        self.assertTrue(any("basic_salary" in details for details in admin_details), admin_details[:2])

        # بند ٢٦: «مشاهدة فقط» فقد audit:view، فالسجل كله 403 قبل أن يُقرأ صف.
        # حجب تفاصيل الأجر داخل الصف يغطيه
        # test_audit_viewer_without_payroll_permission_sees_redacted_details.
        self._as(self.viewer)
        viewer_rows = self.client.get("/api/audit/logs/", {"resource_type": "employee"})
        self.assertEqual(viewer_rows.status_code, 403, viewer_rows.content)

    def test_recruitment_offer_salary_hidden_from_viewer(self):
        from hr.models import RecruitmentCandidate, RecruitmentOffer, RecruitmentRequest
        from hr.serializers import RecruitmentOfferSerializer
        from rest_framework.test import APIRequestFactory

        # طلب التوظيف صار مرتبطًا بشركة (عمود غير قابل للفراغ)، فالتست يمررها.
        request = RecruitmentRequest.objects.create(title="مطلوب محاسب", requested_by=self.user, company=self.company)
        candidate = RecruitmentCandidate.objects.create(request=request, full_name="مرشح")
        offer = RecruitmentOffer.objects.create(
            candidate=candidate,
            salary=Decimal("9000"),
            start_date=datetime.date(2027, 1, 1),
            branch=self.branch,
        )

        def data_for(user):
            # السيريالايزر يقرأ request.query_params — أي طلب DRF لا WSGI خام.
            from rest_framework.request import Request

            drf_request = Request(APIRequestFactory().get("/"))
            drf_request.user = user
            return RecruitmentOfferSerializer(offer, context={"request": drf_request}).data

        self.assertNotIn("salary", data_for(self.viewer))
        self.assertEqual(Decimal(data_for(self.user)["salary"]), Decimal("9000.0000"))

    def test_insurance_event_wage_hidden_from_viewer(self):
        from hr.models import EmployeeInsuranceEvent

        event = EmployeeInsuranceEvent.objects.create(
            employee=self.employee,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=datetime.date(2026, 6, 1),
            insurance_wage_snapshot=Decimal("25000"),
        )
        self._as(self.viewer)
        resp = self.client.get("/api/hr/employee-insurance-events/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(item for item in resp.data["results"] if item["id"] == event.pk)
        self.assertNotIn("insurance_wage_snapshot", row)

    def test_family_member_national_id_hidden_and_write_blocked(self):
        from hr.models import EmployeeFamilyMember

        member = EmployeeFamilyMember.objects.create(
            employee=self.employee,
            full_name="ابن الموظف",
            relationship="son",
            national_id="29001011201234",
        )
        self._as(self.viewer)
        resp = self.client.get("/api/hr/employee-family-members/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(item for item in resp.data["results"] if item["id"] == member.pk)
        self.assertNotIn("national_id", row)

        self._as(self.editor)
        blocked = self.client.patch(
            f"/api/hr/employee-family-members/{member.pk}/",
            {"national_id": "29001011209999"},
            format="json",
        )
        self.assertEqual(blocked.status_code, 403, blocked.content)
        member.refresh_from_db()
        self.assertEqual(member.national_id, "29001011201234")

    def test_editor_without_payroll_cannot_write_employee_bank_or_id(self):
        self._as(self.editor)
        for field, value in (
            ("national_id", "29001011201234"),
            ("bank_account", "1234567890"),
            ("insurance_wage", "5000"),
        ):
            resp = self.client.patch(f"/api/hr/employees/{self.employee.pk}/", {field: value}, format="json")
            self.assertEqual(resp.status_code, 403, f"{field}: {resp.content}")
        # تعديل بيانات وظيفية عادية يبقى مسموحًا.
        resp = self.client.patch(f"/api/hr/employees/{self.employee.pk}/", {"phone": "01000000000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_import_export_employees_hides_the_salary_column(self):
        from openpyxl import load_workbook

        self._as(self.viewer)
        resp = self.client.get("/api/import_export/export/", {"entity": "employees"})
        self.assertEqual(resp.status_code, 200, resp.content)
        headers = [cell.value for cell in load_workbook(io.BytesIO(resp.content)).active[1]]
        self.assertNotIn("الراتب الأساسي", headers)
        self.assertIn("كود الموظف", headers)

        self._as(self.user)
        resp = self.client.get("/api/import_export/export/", {"entity": "employees"})
        self.assertEqual(resp.status_code, 200, resp.content)
        headers = [cell.value for cell in load_workbook(io.BytesIO(resp.content)).active[1]]
        self.assertIn("الراتب الأساسي", headers)

    def test_eos_settlements_need_payroll_permission(self):
        self._as(self.viewer)
        resp = self.client.get("/api/hr/eos-settlements/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 403, resp.content)
        self._as(self.user)
        resp = self.client.get("/api/hr/eos-settlements/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_audit_viewer_without_payroll_permission_sees_redacted_details(self):
        """قارئ السجل بلا hr:view_payroll يقرأ الصفوف بلا أجر.

        بعد سحب audit:view من «مشاهدة فقط» (بند ٢٦) صار اختبار المشاهد 403،
        فحجب تفاصيل الأجر داخل الصف ما بقاش مغطى لأي دور افتراضي. الدور
        المخصص (audit:view فقط) هو الحالة التي تثبت الحجب نفسه.
        """
        from permissions.models import Permission, Role, RolePermission
        from permissions.services import assign_role

        resp = self.client.post(
            "/api/hr/employees/",
            {
                "code": "E-AUDIT-2",
                "full_name_ar": "موظف تدقيق ٢",
                "branch": self.branch.pk,
                "hire_date": "2026-01-01",
                "basic_salary": "13000",
                "insurance_wage": "13000",
                "currency": self.company.currency.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        role = Role.objects.create(company=self.company, code="auditor", name_ar="مراجع")
        RolePermission.objects.create(role=role, permission=Permission.objects.get(module__code="audit", action="view"))
        auditor = make_user(self.company, self.branch, "auditor-lm003", "viewer", self.roles)
        assign_role(auditor, role, self.company, self.branch)
        self.client.force_authenticate(user=auditor)
        rows = self.client.get("/api/audit/logs/", {"resource_type": "employee"})
        self.assertEqual(rows.status_code, 200, rows.content)
        details = [json.dumps(row["details"], ensure_ascii=False) for row in rows.json()["results"] if row["details"]]
        self.assertTrue(details, "لا صفوف تدقيق للمراجع — التست لا يغطي الحجب")
        for row_details in details:
            self.assertNotIn("basic_salary", row_details)
            self.assertNotIn("insurance_wage", row_details)
