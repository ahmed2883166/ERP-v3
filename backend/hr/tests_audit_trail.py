"""اختبارات أثر التدقيق في الموارد البشرية: تعديل دورة المرتبات،
إعادة الاحتساب، سجلات الحضور، وطلبات الإجازة وحالات اعتمادها.

القاعدة: لا تغيير في بيانات دورة مرتبات أو حضور أو إجازة بلا حدث
تدقيق يحمل الفاعل والوقت والقيم القديمة والجديدة.
"""

from decimal import Decimal

from audit.models import AuditLog
from hr.tests import HrTestBase


class _AuditAssertions(HrTestBase):
    def _entries(self, resource_type, action=None, object_id=None):
        qs = AuditLog.objects.filter(resource_type=resource_type)
        if action is not None:
            qs = qs.filter(action=action)
        if object_id is not None:
            qs = qs.filter(object_id=object_id)
        return qs.order_by("created_at", "pk")

    def _changes(self, entry):
        return {change["field"]: (change["old"], change["new"]) for change in entry.details["changes"]}


class PayrollCycleAuditTests(_AuditAssertions):
    def test_cycle_create_and_edit_logged_with_old_and_new(self):
        cycle_id = self._cycle()
        created = self._entries("payroll_cycle", "create", cycle_id).first()
        self.assertIsNotNone(created, "إنشاء دورة المرتبات بلا حدث تدقيق")
        self.assertEqual(created.user, self.user)
        self.assertEqual(created.company, self.company)
        self.assertEqual(created.details["snapshot"]["payment_date"], "2027-02-05")

        resp = self.client.patch(
            f"/api/hr/payroll-cycles/{cycle_id}/",
            {"payment_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entries("payroll_cycle", "update", cycle_id).first()
        self.assertIsNotNone(entry, "تعديل بيانات الدورة بلا حدث تدقيق")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(self._changes(entry)["payment_date"], ("2027-02-05", "2027-02-10"))

        # حفظ بلا تغيير فعلي لا يضيف حدثًا.
        resp = self.client.patch(
            f"/api/hr/payroll-cycles/{cycle_id}/",
            {"payment_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._entries("payroll_cycle", "update", cycle_id).count(), 1)

    def test_recalculation_logs_actor_and_result_deltas(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        first = self._entries("payroll_cycle", "calculate", cycle_id).first()
        self.assertIsNotNone(first, "الاحتساب بلا حدث تدقيق")
        self.assertEqual(first.user, self.user)
        self.assertEqual(first.details["employees_before"], 0)
        self.assertEqual(first.details["employees_after"], 1)
        first_net = first.details["totals_after"]["net"]

        # موظف جديد ثم إعادة احتساب: الحدث المستقل يحمل من أعاد الاحتساب
        # والإجماليات قبل/بعد وصافي كل موظف تغيّر.
        self._employee(code="E002", basic="20000")
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        again = self._entries("payroll_cycle", "recalculate", cycle_id).first()
        self.assertIsNotNone(again, "إعادة الاحتساب بلا حدث تدقيق")
        self.assertEqual(again.user, self.user)
        self.assertEqual(again.details["employees_before"], 1)
        self.assertEqual(again.details["employees_after"], 2)
        self.assertEqual(again.details["totals_before"]["net"], first_net)
        changed = {row["employee"]: row for row in again.details["changed_employees"]}
        self.assertEqual(set(changed), {"E002"})
        self.assertIsNone(changed["E002"]["net_before"])
        self.assertNotEqual(changed["E002"]["net_after"], "0.00")
        self.assertGreater(
            Decimal(again.details["totals_after"]["net"]),
            Decimal(again.details["totals_before"]["net"]),
        )


class AttendanceAuditTests(_AuditAssertions):
    def test_attendance_create_update_delete_logged(self):
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/attendance/",
            {"employee": employee.pk, "work_date": "2027-01-05", "status": "present", "worked_hours": "8"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        record_id = resp.data["id"]
        created = self._entries("attendance", "create", record_id).first()
        self.assertIsNotNone(created, "إنشاء سجل الحضور بلا حدث تدقيق")
        self.assertEqual(created.user, self.user)
        self.assertEqual(created.company, self.company)
        self.assertEqual(created.details["snapshot"]["status"], "present")

        resp = self.client.patch(
            f"/api/hr/attendance/{record_id}/",
            {"status": "unpaid_leave", "notes": "تصحيح بعد مراجعة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entries("attendance", "update", record_id).first()
        self.assertIsNotNone(entry, "تعديل سجل الحضور بلا حدث تدقيق")
        changes = self._changes(entry)
        self.assertEqual(changes["status"], ("present", "unpaid_leave"))
        self.assertEqual(changes["notes"], ("", "تصحيح بعد مراجعة"))

        resp = self.client.delete(f"/api/hr/attendance/{record_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        entry = self._entries("attendance", "delete", record_id).first()
        self.assertIsNotNone(entry, "حذف سجل الحضور بلا حدث تدقيق")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.details["snapshot"]["status"], "unpaid_leave")
        self.assertEqual(entry.details["snapshot"]["work_date"], "2027-01-05")


class LeaveRequestAuditTests(_AuditAssertions):
    def _leave(self, start="2027-01-10", end="2027-01-12", days="3"):
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": self.employee.pk,
                "kind": "annual",
                "start_date": start,
                "end_date": end,
                "days": days,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def setUp(self):
        super().setUp()
        self.employee = self._employee()

    def test_leave_create_update_approve_reject_delete_logged(self):
        leave_id = self._leave()
        created = self._entries("leave_request", "create", leave_id).first()
        self.assertIsNotNone(created, "إنشاء طلب الإجازة بلا حدث تدقيق")
        self.assertEqual(created.user, self.user)
        self.assertEqual(created.details["snapshot"]["status"], "pending")

        resp = self.client.patch(
            f"/api/hr/leave-requests/{leave_id}/",
            {"reason": "ظرف عائلي"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entries("leave_request", "update", leave_id).first()
        self.assertIsNotNone(entry, "تعديل طلب الإجازة بلا حدث تدقيق")
        self.assertEqual(self._changes(entry)["reason"], ("", "ظرف عائلي"))

        resp = self.client.post(f"/api/hr/leave-requests/{leave_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        approved = self._entries("leave_request", "approve", leave_id).first()
        self.assertIsNotNone(approved, "اعتماد طلب الإجازة بلا حدث تدقيق")
        self.assertEqual(approved.user, self.user)
        self.assertEqual(approved.details["from_status"], "pending")
        self.assertEqual(approved.details["to_status"], "approved")
        self.assertEqual(approved.details["snapshot"]["status"], "approved")

        rejected_id = self._leave(start="2027-01-20", end="2027-01-21", days="2")
        resp = self.client.post(f"/api/hr/leave-requests/{rejected_id}/reject/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rejected = self._entries("leave_request", "reject", rejected_id).first()
        self.assertIsNotNone(rejected, "رفض طلب الإجازة بلا حدث تدقيق")
        self.assertEqual(rejected.user, self.user)
        self.assertEqual(rejected.details["to_status"], "rejected")

        deleted_id = self._leave(start="2027-01-25", end="2027-01-26", days="2")
        resp = self.client.delete(f"/api/hr/leave-requests/{deleted_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        deleted = self._entries("leave_request", "delete", deleted_id).first()
        self.assertIsNotNone(deleted, "حذف طلب الإجازة بلا حدث تدقيق")
        self.assertEqual(deleted.user, self.user)
        self.assertEqual(deleted.details["snapshot"]["start_date"], "2027-01-25")
