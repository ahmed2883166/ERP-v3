"""إنشاء الموظف عبر الـAPI: كود جهاز البصمة اختياري فعلاً.

النموذج يعرّف device_code بـ blank=True، والشاشة ترسله فارغًا ("") عندما
يتركه المستخدم خاليًا. لكن DRF يعتبر أي حقل داخل UniqueConstraint مطلوبًا،
فطلب لا يحمل الحقل أصلًا (سكربت أو عميل تاني) بيترفض 400 «هذا الحقل مطلوب»
رغم إن الحقل اختياري.

الاختبارات تثبّت: الإنشاء بلا الحقل، وبقيمة فارغة زي الشاشة، ورفض تكرار
القيمة غير الفارغة (القيود الفريدة تبقى قائمة بعد التغيير).
"""

from hr.models import Employee
from hr.tests import HrTestBase


class EmployeeCreateDeviceCodeTests(HrTestBase):
    def _body(self, code="E100", **extra):
        body = {
            "code": code,
            "full_name_ar": "أحمد محمد",
            "branch": self.branch.pk,
            "hire_date": "2026-01-01",
            "basic_salary": "25000",
            "currency": self.company.currency.pk,
            "is_insured": True,
            "insurance_wage": "25000",
        }
        body.update(extra)
        return body

    def test_create_without_device_code_key_succeeds(self):
        # عميل لا يعرف الحقل أصلًا — مثل سكربت أو تطبيق موبايل.
        resp = self.client.post("/api/hr/employees/", self._body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        employee = Employee.objects.get(pk=resp.data["id"])
        self.assertEqual(employee.device_code, "")

    def test_create_with_blank_device_code_succeeds(self):
        # مسار الشاشة نفسه: الحقل يُرسل فارغًا عندما يتركه المستخدم خاليًا.
        resp = self.client.post("/api/hr/employees/", self._body(code="E101", device_code=""), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Employee.objects.get(pk=resp.data["id"]).device_code, "")

    def test_duplicate_device_code_still_rejected(self):
        first = self.client.post("/api/hr/employees/", self._body(code="E102", device_code="FP-7"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post("/api/hr/employees/", self._body(code="E103", device_code="FP-7"), format="json")
        self.assertEqual(second.status_code, 400, second.content)
        # القيد الشرطي يمنع التكرار، والموظف التاني مااتعملش.
        self.assertEqual(Employee.objects.filter(device_code="FP-7").count(), 1)
        self.assertFalse(Employee.objects.filter(code="E103").exists())
