"""مراجعة 16 ديسمبر — البند 82 (بقية الحماية): يوم له بصمات لا يُفرَّغ.

التصحيح اليدوي المحفوظ (`manual_override`) صار محميًا من الكتابة فوقه، لكن
كان يبقى منفذٌ آخر يطمس التصحيح: **تفريغ مفتاح اليوم** نفسه. المزوّج يجمّع
البصمات بـ(الموظف، يوم البصمة المحلي)، فأي حذف للسجل أو نقلٍ لتاريخه/موظفه
يترك اليوم الأصلي فراغًا يعيد المزوّج ملأه «حاضر» بساعات البصمات عند أول
استيراد تالٍ — فيُمحى الحذف/النقل وكأنه لم يكن.

الإصلاح (ممارسة ERP القياسية): سجل الحضور المولَّد من بصمات يُصحَّح لا
يُحذف ولا يُنقل. الحذف أو النقل مرفوض برسالة تشرح البديل (تصحيح الحالة).
"""

import datetime
from decimal import Decimal

from django.contrib.admin.sites import site
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from hr.models import AttendanceRecord, Employee
from hr.tests import make_company

URL = "/api/hr/attendance/"


class PunchDayVacateTests(TestCase):
    def setUp(self):
        from integrations.services import commit_punches

        self.commit_punches = commit_punches
        self.company, self.branch, self.user, _roles = make_company()
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-82V",
            device_code="FP-82V",
            full_name_ar="موظف حماية اليوم",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.day = datetime.date(2026, 6, 1)

    def _punch(self, when, kind):
        return self.commit_punches(
            self.company,
            [{"device_code": "FP-82V", "punched_at": when, "punch_type": kind}],
        )

    def _record(self, employee=None):
        return AttendanceRecord.objects.filter(employee=employee or self.employee, work_date=self.day).first()

    # ------------------------------------------------------------------
    # سيناريو التقرير نفسه: تصحيح يدوي إلى غياب مؤكد ثم بصمة خروج لاحقة.
    # ------------------------------------------------------------------
    def test_report_scenario_manual_absent_survives_later_out_punch(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(f"{URL}{record.pk}/", {"status": "absent", "worked_hours": "0.00"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self._punch("2026-06-01 18:00:00", "out")
        record = self._record()
        self.assertEqual(record.status, AttendanceRecord.Status.ABSENT)
        self.assertEqual(record.worked_hours, Decimal("0.00"))
        self.assertTrue(record.manual_override)

    def test_manual_absent_survives_device_ingest(self):
        from integrations.services import ingest_device_punches, issue_device_token

        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        self.client.patch(f"{URL}{record.pk}/", {"status": "absent"}, format="json")
        device, _raw = issue_device_token(self.company, label="جهاز 82", branch=self.branch)
        ingest_device_punches(
            device, [{"device_code": "FP-82V", "punched_at": "2026-06-01 18:00:00", "punch_type": "out"}]
        )
        self.assertEqual(self._record().status, AttendanceRecord.Status.ABSENT)

    # ------------------------------------------------------------------
    # التفريغ: حذف أو نقل يوم له بصمات
    # ------------------------------------------------------------------
    def test_delete_of_punch_backed_day_is_refused_and_day_survives_next_import(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.delete(f"{URL}{record.pk}/")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("بصمات", str(resp.data))
        # اليوم باقٍ، والاستيراد التالي لا يجد فراغًا يملأه بسجل بصمة جديد.
        self.assertIsNotNone(self._record())
        self._punch("2026-06-01 18:00:00", "out")
        record = self._record()
        self.assertEqual(record.worked_hours, Decimal("9.00"))
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)

    def test_delete_of_manual_day_without_punches_still_works(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=self.day,
            status=AttendanceRecord.Status.ABSENT,
            entered_by=self.user,
            manual_override=True,
        )
        resp = self.client.delete(f"{URL}{record.pk}/")
        self.assertEqual(resp.status_code, 204, resp.data)
        self.assertIsNone(self._record())

    def test_moving_work_date_of_punch_backed_day_is_refused(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(f"{URL}{record.pk}/", {"work_date": "2026-06-02"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(self._record().work_date, self.day)

    def test_moving_employee_of_punch_backed_day_is_refused(self):
        other = Employee.objects.create(
            company=self.company,
            code="E-82W",
            device_code="FP-82W",
            full_name_ar="موظف ثانٍ",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(f"{URL}{record.pk}/", {"employee": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(self._record().employee_id, self.employee.pk)

    def test_notes_only_edit_of_punch_backed_day_still_allowed(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        resp = self.client.patch(f"{URL}{record.pk}/", {"notes": "ملاحظة إدارية"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_admin_delete_of_punch_backed_day_is_refused(self):
        self._punch("2026-06-01 09:00:00", "in")
        record = self._record()
        request = RequestFactory().post("/admin/hr/attendancerecord/")
        setattr(request, "session", {})
        setattr(request, "_messages", FallbackStorage(request))
        model_admin = site._registry[AttendanceRecord]
        model_admin.delete_model(request, record)
        self.assertIsNotNone(self._record())

    def test_admin_bulk_delete_keeps_punch_backed_days_and_deletes_the_rest(self):
        self._punch("2026-06-01 09:00:00", "in")
        punched = self._record()
        manual = AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2026, 6, 3),
            status=AttendanceRecord.Status.ABSENT,
            entered_by=self.user,
            manual_override=True,
        )
        request = RequestFactory().post("/admin/hr/attendancerecord/")
        setattr(request, "session", {})
        setattr(request, "_messages", FallbackStorage(request))
        model_admin = site._registry[AttendanceRecord]
        model_admin.delete_queryset(request, AttendanceRecord.objects.filter(pk__in=[punched.pk, manual.pk]))
        self.assertIsNotNone(self._record())
        self.assertFalse(AttendanceRecord.objects.filter(pk=manual.pk).exists())
