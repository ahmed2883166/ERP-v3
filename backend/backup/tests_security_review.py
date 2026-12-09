"""اختبارات انحدار لمراجعة الأمان الخارجية — البند SEC-01.

جدول النسخ المجدول كان يقبل تعديل حقل company: من يملك backup:manage في
شركة يستطيع PATCH واحد ينقل الجدول إلى شركة أخرى (أثبتته المراجعة على
النسخة الحية، وثبّته هذا الملف قبل الإصلاح). الحقل الآن للقراءة فقط في
المسلسل، والشركة مثبَّتة في perform_update.
"""

from datetime import time as dtime

from django.test import TestCase
from rest_framework.test import APIClient

from backup.models import BackupSchedule
from core.services import create_company_with_setup
from retail.tests import make_company


class BackupScheduleCompanyPinningTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.other = create_company_with_setup(name="شركة أخرى")
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(3, 0),
            keep_n=3,
            is_active=True,
        )

    def _url(self):
        return f"/api/backup/schedules/{self.schedule.pk}/"

    def test_patch_company_cannot_move_schedule_to_another_company(self):
        response = self.client.patch(self._url(), {"company": self.other.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("company", response.json())
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.company_id, self.company.pk)

    def test_put_company_cannot_move_schedule_to_another_company(self):
        response = self.client.put(
            self._url(),
            {
                "company": self.other.pk,
                "frequency": "daily",
                "time_of_day": "03:00",
                "keep_n": 3,
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.company_id, self.company.pk)

    def test_normal_edit_still_works(self):
        """الواجهة تعدّل is_active وحده — يجب أن يبقى يعمل بعد التثبيت."""
        response = self.client.patch(self._url(), {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.schedule.refresh_from_db()
        self.assertFalse(self.schedule.is_active)
        self.assertEqual(self.schedule.company_id, self.company.pk)

    def test_create_refuses_company_sent_by_client(self):
        """الإنشاء لا يقبل company من العميل: تُرفض صراحةً لا تُحفظ بصمت."""
        response = self.client.post(
            "/api/backup/schedules/",
            {"company": self.other.pk, "frequency": "daily", "time_of_day": "04:00", "keep_n": 2},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(BackupSchedule.objects.exclude(pk=self.schedule.pk).count(), 0)

    def test_create_without_company_lands_in_request_company(self):
        response = self.client.post(
            "/api/backup/schedules/",
            {"frequency": "daily", "time_of_day": "04:00", "keep_n": 2},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        created = BackupSchedule.objects.exclude(pk=self.schedule.pk).get()
        self.assertEqual(created.company_id, self.company.pk)
