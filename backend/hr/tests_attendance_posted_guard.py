"""اختبارات انحدار لقفل الحضور داخل فترة مرتبات مرحّلة أو مصروفة.

القاعدة: لا إضافة ولا تعديل ولا حذف لسجل حضور يقع يومه داخل دورة
مرتبات مرحّلة (POSTED) أو مصروفة (PAID) لشركة الموظف، مع رسالة عربية
تطلب عكس الترحيل/الصرف أولًا. دورة المسودة والمحتسبة تبقى قابلة
للتعديل، وكذلك أي يوم خارج كل الدورات.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError

from hr.models import AttendanceRecord, PayrollCycle
from hr.tests import HrTestBase

POSTED_DAY = datetime.date(2027, 1, 15)  # داخل دورة يناير 2027
OUTSIDE_DAY = datetime.date(2026, 6, 10)  # خارج أي دورة


class AttendancePostedCycleGuardTests(HrTestBase):
    def _create(self, employee, work_date=POSTED_DAY, hours="8"):
        return self.client.post(
            "/api/hr/attendance/",
            {
                "employee": employee.pk,
                "work_date": str(work_date),
                "status": "present",
                "worked_hours": hours,
            },
            format="json",
        )

    def _cycle_at(self, stage):
        cycle_id = self._cycle()
        if stage != "draft":
            self._run_cycle_to(cycle_id, stage)
        return PayrollCycle.objects.get(pk=cycle_id)

    def _assert_locked(self, resp):
        self.assertEqual(resp.status_code, 400, resp.content)
        # الرسالة تطلب عكس الترحيل/الصرف صراحةً، لا مجرد «غير مسموح».
        self.assertIn("اعكس ترحيل", str(resp.data))

    def test_create_inside_posted_cycle_refused(self):
        employee = self._employee()
        self._cycle_at("posted")
        resp = self._create(employee)
        self._assert_locked(resp)
        self.assertFalse(AttendanceRecord.objects.filter(employee=employee, work_date=POSTED_DAY).exists())

    def test_edit_inside_posted_cycle_refused(self):
        employee = self._employee()
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        self._cycle_at("posted")
        resp = self.client.patch(f"/api/hr/attendance/{record_id}/", {"worked_hours": "6"}, format="json")
        self._assert_locked(resp)
        self.assertEqual(AttendanceRecord.objects.get(pk=record_id).worked_hours, Decimal("8.00"))

    def test_delete_inside_posted_cycle_refused(self):
        employee = self._employee()
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        self._cycle_at("posted")
        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self._assert_locked(resp)
        self.assertTrue(AttendanceRecord.objects.filter(pk=record_id).exists())

    def test_paid_cycle_locks_attendance(self):
        employee = self._employee()
        resp = self._create(employee)
        record_id = resp.data["id"]
        cycle = self._cycle_at("posted")
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=PayrollCycle.Status.PAID)
        resp = self.client.patch(f"/api/hr/attendance/{record_id}/", {"worked_hours": "6"}, format="json")
        self._assert_locked(resp)
        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self._assert_locked(resp)

    def test_employee_without_result_in_posted_cycle_is_locked(self):
        """الفترة مقفلة على الشركة كلها لا على موظفي نتائج الدورة فقط."""
        employee = self._employee()
        cycle = self._cycle_at("posted")
        # موظف أُضيف بعد الترحيل: لا نتيجة مرتبات له في الدورة المرحلة.
        late_employee = self._employee(code="E900")
        self.assertFalse(cycle.results.filter(employee=late_employee).exists())
        resp = self._create(late_employee)
        self._assert_locked(resp)
        self.assertFalse(AttendanceRecord.objects.filter(employee=late_employee).exists())
        # ولا يُسمح أيضًا بحذف سجل قديم لذلك الموظف في اليوم المقفل.
        record = AttendanceRecord.objects.create(
            employee=employee, work_date=datetime.date(2026, 12, 31), status=AttendanceRecord.Status.PRESENT
        )
        resp = self.client.patch(f"/api/hr/attendance/{record.pk}/", {"work_date": str(POSTED_DAY)}, format="json")
        self._assert_locked(resp)

    def test_draft_cycle_stays_editable(self):
        employee = self._employee()
        self._cycle_at("draft")
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        resp = self.client.patch(f"/api/hr/attendance/{record_id}/", {"worked_hours": "7"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_calculated_cycle_stays_editable(self):
        employee = self._employee()
        self._cycle_at("calculated")
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        resp = self.client.patch(f"/api/hr/attendance/{record_id}/", {"worked_hours": "7"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_day_outside_any_cycle_stays_editable(self):
        employee = self._employee()
        self._cycle_at("posted")
        resp = self._create(employee, work_date=OUTSIDE_DAY)
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        resp = self.client.patch(f"/api/hr/attendance/{record_id}/", {"worked_hours": "7"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_model_guard_refuses_direct_write(self):
        """حماية النموذج نفسها: أي كتابة خارج الواجهة تُرفض كذلك."""
        employee = self._employee()
        self._cycle_at("posted")
        with self.assertRaises(DjangoValidationError):
            AttendanceRecord.objects.create(employee=employee, work_date=POSTED_DAY)
