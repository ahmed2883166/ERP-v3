"""مراجعة 16 ديسمبر — القسم 6، البند 20 (92): توكن جهاز البصمة.

قبل الإصلاح: `_bearer_token` كان يقبل `?token=` على كل المسارات (تسرب في
سجلات الخادم)، و`IclockView._device` كان يقبل طلبًا بلا `SN` حتى لو التوكن
مربوطًا برقم تسلسلي، ولا حدّ معدل على ingest/iclock.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from .models import DeviceToken
from .tests import make_company

INGEST_URL = "/api/integrations/device/punches/"
ICLOCK_URL = "/api/integrations/iclock/cdata/"


class DeviceTokenHardeningTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _approver = make_company(country="EG", currency="EGP")
        self.device, self.raw_token = DeviceToken.objects and (None, None) or (None, None)
        from .services import issue_device_token

        self.device, self.raw_token = issue_device_token(
            self.company, label="جهاز", branch=self.branch, serial_number="SN-1"
        )
        self.client = APIClient()

    def test_json_ingest_rejects_token_in_query_string(self):
        resp = self.client.post(f"{INGEST_URL}?token={self.raw_token}", {"rows": []}, format="json")
        self.assertEqual(resp.status_code, 401, resp.content)

    def test_json_ingest_accepts_bearer_header(self):
        resp = self.client.post(
            INGEST_URL,
            {"rows": [{"employee_code": "FP-7", "punch_time": "2026-12-16 09:00:00", "punch_type": "IN"}]},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
        )
        self.assertIn(resp.status_code, (201,), resp.content)

    def test_iclock_still_accepts_query_token_for_legacy_devices(self):
        resp = self.client.get(f"{ICLOCK_URL}?token={self.raw_token}&SN=SN-1")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_iclock_rejects_missing_serial_when_token_is_bound_to_one(self):
        resp = self.client.get(f"{ICLOCK_URL}?token={self.raw_token}")
        self.assertEqual(resp.status_code, 401, resp.content)

    def test_device_ingest_views_are_rate_limited(self):
        from .views import DeviceIngestThrottle, DevicePunchIngestView, IclockView

        self.assertIn(DeviceIngestThrottle, DevicePunchIngestView.throttle_classes)
        self.assertIn(DeviceIngestThrottle, IclockView.throttle_classes)


class PunchIntegrityTests(TestCase):
    """القسم 6، البند 10 (82): بصمة مستقبلية، طمس تصحيح يدوي، وربط بصمة
    بموظف فرع آخر."""

    def setUp(self):
        import datetime as _dt

        from hr.models import AttendanceRecord, Employee

        self.company, self.branch, self.user, _approver = make_company(country="EG", currency="EGP")
        self.other = __import__("core.models", fromlist=["Branch"]).Branch.objects.create(
            company=self.company, name="فرع ثانٍ"
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-1",
            device_code="FP-1",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=_dt.date(2026, 1, 1),
            basic_salary=__import__("decimal").Decimal("5000"),
            currency=self.company.currency,
        )
        self.outsider = Employee.objects.create(
            company=self.company,
            code="E-2",
            device_code="FP-2",
            full_name_ar="موظف فرع آخر",
            branch=self.other,
            hire_date=_dt.date(2026, 1, 1),
            basic_salary=__import__("decimal").Decimal("5000"),
            currency=self.company.currency,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self._dt = _dt
        self._AttendanceRecord = AttendanceRecord

    def test_future_punch_is_rejected_in_preview(self):
        from integrations.services import preview_punches

        future = (self._dt.datetime.now() + self._dt.timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        result = preview_punches(self.company, [{"device_code": "FP-1", "punched_at": future, "punch_type": "in"}])
        self.assertEqual(result["valid"], 0)
        self.assertTrue(any("مستقبلي" in e for row in result["errors"] for e in row["errors"]))

    def test_manual_attendance_correction_is_not_overwritten_by_punches(self):
        from integrations.services import commit_punches

        day = self._dt.date(2026, 6, 1)
        record = self._AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=day,
            status=self._AttendanceRecord.Status.ABSENT,
            notes="غياب مؤكد بتحقيق إداري",
            entered_by=self.user,
        )
        commit_punches(
            self.company,
            [{"device_code": "FP-1", "punched_at": "2026-06-01 09:00:00", "punch_type": "in"}],
            user=self.user,
        )
        record.refresh_from_db()
        self.assertEqual(record.status, self._AttendanceRecord.Status.ABSENT)
        self.assertEqual(record.notes, "غياب مؤكد بتحقيق إداري")

    def test_matching_a_punch_to_another_branch_employee_is_refused(self):
        from integrations.models import RawPunch
        from integrations.services import match_raw_punch

        punch = RawPunch.objects.create(
            company=self.company,
            branch=self.branch,
            device_code="FP-2",
            punched_at=self._dt.datetime(2026, 6, 1, 9, 0, tzinfo=self._dt.timezone.utc),
            punch_type=RawPunch.PunchType.IN,
        )
        with self.assertRaises(ValueError):
            match_raw_punch(punch, self.outsider, user=self.user)
        punch.refresh_from_db()
        self.assertIsNone(punch.employee_id)
