"""مراجعة 16 ديسمبر — البند 82 (جزئي): مزوّج البصمات يطمس التصحيح اليدوي.

قبل الإصلاح كان `pair_punches` يستنتج «سجل يدوي» من نص الملاحظات
(`entered_by` مضبوط + الملاحظات لا تبدأ بـ«بصمة:»). فسجل أنشأته البصمة ثم
صحّحه إنسان من شاشة الحضور يبقى نص ملاحظاته «بصمة: …» فيُعاد كتابته، وسجل
استوردته بصمة جهاز بلا مستخدم `entered_by` فيه فارغ فيُطمس كذلك.

الإصلاح: حقل مخزَّن `manual_override` يُضبط عند أي كتابة بشرية (شاشة الحضور
أو الإدارة)، والمزوّج يتخطى أي سجل مضبوط مهما كانت حالته.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import AttendanceRecord, Employee
from hr.tests import make_company

ATTENDANCE_URL = "/api/hr/attendance/"


class ManualAttendanceOverrideTests(TestCase):
    def setUp(self):
        from integrations.services import commit_punches

        self.commit_punches = commit_punches
        self.company, self.branch, self.user, _roles = make_company()
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-82",
            device_code="FP-82",
            full_name_ar="موظف البند 82",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.day = datetime.date(2026, 6, 1)

    def _punch(self, when, kind):
        self.commit_punches(
            self.company,
            [{"device_code": "FP-82", "punched_at": when, "punch_type": kind}],
        )

    def _record(self):
        return AttendanceRecord.objects.get(employee=self.employee, work_date=self.day)

    def test_manual_edit_of_device_created_record_survives_pairing(self):
        """السجل أنشأته بصمة جهاز (بلا مستخدم) ثم عدّله إنسان: التعديل يبقى."""
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        # حالة البداية: سجل بصمة خالص — بلا مستخدم، وملاحظاته تبدأ بـ«بصمة:».
        self.assertIsNone(record.entered_by_id)
        self.assertTrue(record.notes.startswith("بصمة:"))
        self.assertFalse(record.manual_override)

        resp = self.client.patch(
            f"{ATTENDANCE_URL}{record.pk}/",
            {"worked_hours": "4.50", "late_minutes": 25},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertTrue(record.manual_override)
        notes_after_edit = record.notes

        # بصمة خروج جديدة تصل بعد التصحيح: المزوّج لا يعيد كتابة اليوم.
        self._punch("2026-06-01 18:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("4.50"))
        self.assertEqual(record.late_minutes, 25)
        self.assertEqual(record.notes, notes_after_edit)
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertTrue(record.manual_override)

    def test_client_cannot_clear_the_override_flag(self):
        """الوسم للقراءة فقط: إرساله في الطلب لا يلغي الحماية."""
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(
            f"{ATTENDANCE_URL}{record.pk}/",
            {"worked_hours": "3.00", "manual_override": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertTrue(record.manual_override)
        self._punch("2026-06-01 17:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("3.00"))

    def test_manually_created_record_is_marked_and_not_overwritten(self):
        resp = self.client.post(
            ATTENDANCE_URL,
            {
                "employee": self.employee.pk,
                "work_date": str(self.day),
                "status": "present",
                "worked_hours": "6.00",
                "notes": "تسجيل يدوي قبل تركيب الجهاز",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        record = self._record()
        self.assertTrue(record.manual_override)

        self._punch("2026-06-01 09:00:00", "in")
        self._punch("2026-06-01 17:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("6.00"))
        self.assertEqual(record.notes, "تسجيل يدوي قبل تركيب الجهاز")

    def test_punch_owned_record_is_still_updated_by_later_import(self):
        """السلوك القديم للحالات غير المصححة يدويًا لم يتغير."""
        self._punch("2026-06-01 09:00:00", "in")
        self._punch("2026-06-01 12:00:00", "out")
        record = self._record()
        self.assertEqual(record.worked_hours, Decimal("3.00"))
        self.assertFalse(record.manual_override)

        self._punch("2026-06-01 17:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("8.00"))
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertFalse(record.manual_override)

    def test_device_ingest_does_not_mark_records_as_manual(self):
        """الاستيراد من جهاز البصمة ما يمرّش بالسيريالايزر: السجل المستورد
        يفضل بلا وسم ويتحدّث باستيراد لاحق (الاستيراد مش معطّل)."""
        from integrations.services import ingest_device_punches, issue_device_token

        device, _raw = issue_device_token(self.company, label="جهاز", branch=self.branch)
        ingest_device_punches(
            device, [{"device_code": "FP-82", "punched_at": "2026-06-01 09:00:00", "punch_type": "in"}]
        )
        record = self._record()
        self.assertFalse(record.manual_override)
        self.assertIsNone(record.entered_by_id)

        ingest_device_punches(
            device, [{"device_code": "FP-82", "punched_at": "2026-06-01 17:00:00", "punch_type": "out"}]
        )
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("8.00"))
        self.assertFalse(record.manual_override)

    def test_leave_and_holiday_are_still_preserved(self):
        """الإجازة/العطلة المسجلة يدويًا (بلا وسم) تبقى كما كانت."""
        leave = AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=self.day,
            status=AttendanceRecord.Status.LEAVE,
        )
        holiday_day = self.day + datetime.timedelta(days=1)
        holiday = AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=holiday_day,
            status=AttendanceRecord.Status.HOLIDAY,
        )

        self._punch("2026-06-01 09:00:00", "in")
        self._punch("2026-06-02 09:00:00", "in")

        leave.refresh_from_db()
        holiday.refresh_from_db()
        self.assertEqual(leave.status, AttendanceRecord.Status.LEAVE)
        self.assertEqual(holiday.status, AttendanceRecord.Status.HOLIDAY)

    def test_legacy_manual_record_without_flag_is_still_preserved(self):
        """سجل يدوي قديم (قبل الهجرة) بلا وسم: الحماية القديمة بالملاحظات تبقى."""
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=self.day,
            status=AttendanceRecord.Status.ABSENT,
            notes="غياب مؤكد بتحقيق إداري",
            entered_by=self.user,
        )
        self.assertFalse(record.manual_override)
        self._punch("2026-06-01 09:00:00", "in")
        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceRecord.Status.ABSENT)
        self.assertEqual(record.notes, "غياب مؤكد بتحقيق إداري")


class ManualOverrideReleaseTests(TestCase):
    """إرجاع اليوم لمزوّج البصمات، ووسم التصحيح بالحقول المؤثرة فقط."""

    setUp = ManualAttendanceOverrideTests.setUp
    _punch = ManualAttendanceOverrideTests._punch
    _record = ManualAttendanceOverrideTests._record

    def test_notes_only_edit_does_not_set_override(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(f"{ATTENDANCE_URL}{record.pk}/", {"notes": "ملاحظة فقط"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertFalse(record.manual_override)
        self._punch("2026-06-01 17:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("8.00"))

    def test_unchanged_time_fields_do_not_set_override(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(
            f"{ATTENDANCE_URL}{record.pk}/", {"status": "present", "late_minutes": record.late_minutes}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertFalse(record.manual_override)

    def test_release_override_returns_day_to_pairing_and_audits(self):
        from audit.models import AuditLog

        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        self.client.patch(f"{ATTENDANCE_URL}{record.pk}/", {"worked_hours": "2.00"}, format="json")
        record.refresh_from_db()
        self.assertTrue(record.manual_override)

        url = f"{ATTENDANCE_URL}{record.pk}/release-override/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 400)
        resp = self.client.post(url, {"reason": "عودة للبصمة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertFalse(record.manual_override)
        event = AuditLog.objects.filter(resource_type="attendance", object_id=record.pk).order_by("-id").first()
        self.assertEqual(event.details.get("reason"), "عودة للبصمة")
        self.assertIn("manual_override", [c["key"] for c in event.details["changes"]])

        self._punch("2026-06-01 17:00:00", "out")
        record.refresh_from_db()
        self.assertEqual(record.worked_hours, Decimal("8.00"))
