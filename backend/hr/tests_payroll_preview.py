"""معاينة احتساب دورة مرتبات بلا حفظ: نفس المحرك، ولا كتابة.

- المعاينة ترجع أرقام كل موظف وسطوره وإجماليات الدورة.
- لا تُنشئ سطر نتيجة، ولا تغيّر حالة الدورة، ولا تقفل سطور المكافآت،
  ولا تكتب سجل تدقيق.
- الأرقام مطابقة لما ينتج عن الاحتساب الفعلي بعدها.
"""


from hr.models import BonusLine, PayrollComponent, PayrollCycle, PayrollResult
from hr.tests import HrTestBase


class PayrollPreviewTests(HrTestBase):
    def _bonus_run(self, employee, amount="5000"):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-PREV",
            name_ar="مكافأة معاينة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
            affects_taxable_base=True,
            is_active=True,
        )
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": "دورة مكافآت",
                "component": component.pk,
                "scope": "list",
                "employees": [employee.pk],
                "calculation": "fixed",
                "value": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        return component

    def test_preview_returns_numbers_without_writing_anything(self):
        employee = self._employee(code="E991", basic="30000", insured=True, insurance_wage="30000")
        self._bonus_run(employee)
        cycle_id = self._cycle()

        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["employees"]), 1)
        row = resp.data["employees"][0]
        self.assertEqual(row["code"], "E991")
        self.assertEqual(row["earnings"], "35000.0000")
        codes = {line["code"] for line in row["lines"]}
        self.assertIn("BONUS-PREV", codes)
        self.assertIn("TAX-BONUS", codes)

        # لم يُكتب شيء: لا نتائج، الدورة ما زالت مسودة، وسطر المكافأة غير مقفول.
        self.assertEqual(PayrollResult.objects.filter(cycle_id=cycle_id).count(), 0)
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.DRAFT)
        self.assertIsNone(BonusLine.objects.get().included_cycle_id)

    def test_preview_matches_the_real_calculation(self):
        employee = self._employee(code="E992", basic="30000", insured=True, insurance_wage="30000")
        cycle_id = self._cycle()
        preview = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_row = preview.data["employees"][0]

        calculated = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(calculated.status_code, 200, calculated.content)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        self.assertEqual(preview_row["net_pay"], str(result.net_pay))
        self.assertEqual(preview_row["earnings"], str(result.earnings_total))
        self.assertEqual(preview_row["deductions"], str(result.employee_deductions_total))

    def test_preview_is_refused_on_a_posted_cycle(self):
        self._employee(code="E993", basic="12000", insured=True, insurance_wage="12000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معتمدة", str(resp.data))
