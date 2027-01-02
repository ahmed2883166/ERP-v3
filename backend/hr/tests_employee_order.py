"""ترتيب الموظفين في الكشوفات بتاريخ التعيين (طلب أحمد ٧:٢٣ م).

- نتائج دورة المرتبات تُقرأ بالأقدم تعيينًا أولًا، والكود فاصل بين نفس التاريخ.
- معاينة الاحتساب بنفس الترتيب.
- القسائم/الكشف المطبوع بنفس الترتيب (من نفس الثابت EMPLOYEE_ORDER).
"""

from hr.models import PayrollResult
from hr.tests import HrTestBase


class EmployeeOrderTests(HrTestBase):
    def test_payroll_results_and_preview_order_by_hire_date(self):
        # الأحدث تعيينًا أولًا في الإنشاء، عشان الترتيب ما يطلعش صدفة.
        self._employee(code="E930", hire="2026-09-01")
        self._employee(code="E910", hire="2020-03-01")
        self._employee(code="E920", hire="2024-05-15")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        codes = list(PayrollResult.objects.filter(cycle_id=cycle_id).values_list("employee__code", flat=True))
        self.assertEqual(codes, ["E910", "E920", "E930"], codes)

        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/preview/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        preview_codes = [row["code"] for row in resp.data["employees"]]
        self.assertEqual(preview_codes, ["E910", "E920", "E930"], preview_codes)

    def test_same_hire_date_falls_back_to_code(self):
        self._employee(code="E942", hire="2025-01-01")
        self._employee(code="E941", hire="2025-01-01")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        codes = list(PayrollResult.objects.filter(cycle_id=cycle_id).values_list("employee__code", flat=True))
        self.assertEqual(codes, ["E941", "E942"], codes)
