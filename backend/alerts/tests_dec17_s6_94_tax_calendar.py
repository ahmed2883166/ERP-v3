"""مراجعة 16 ديسمبر — البند ٩٤: إعداد تقويم ضريبي ثانٍ يرد 500، و`due_day`
يُقلم بصمت (يُحفظ 31 ويُحسب 28).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from alerts.models import TaxFilingSetting
from retail.tests import make_company


class TaxFilingSettingGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_second_setting_is_refused_with_a_clear_400(self):
        TaxFilingSetting.objects.create(company=self.company, frequency="monthly", due_day=15)
        resp = self.client.post(
            "/api/alerts/tax-settings/",
            {"frequency": "quarterly", "due_day": 20},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(TaxFilingSetting.objects.filter(company=self.company).count(), 1)

    def test_due_day_above_28_is_rejected_not_clamped(self):
        resp = self.client.put(
            "/api/alerts/tax-settings/save/",
            {"frequency": "monthly", "due_day": 31},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        setting = TaxFilingSetting.objects.filter(company=self.company).first()
        self.assertTrue(setting is None or setting.due_day <= 28)

    def test_due_day_zero_is_rejected(self):
        resp = self.client.put(
            "/api/alerts/tax-settings/save/",
            {"frequency": "monthly", "due_day": 0},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
