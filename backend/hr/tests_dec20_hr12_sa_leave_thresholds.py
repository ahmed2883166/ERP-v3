"""HR-12 (جزء أ): عتبة الاستحقاق الأعلى للإجازة تتبع بلد الشركة.

قبل الإصلاح: LeavePolicy تُنشأ بافتراضيات مصرية (١٠ سنوات أو سن ٥٠) لكل
بلد، فشركة سعودية جديدة لا تصل إلى ٣٠ يومًا قبل ١٠ سنوات، ونظام العمل
السعودي م109 يرفعها بعد خمس سنوات بلا شرط سن.
"""

from decimal import Decimal

from django.test import TestCase

from hr.services import leave_policy_for

from .tests import make_company


class LeaveThresholdByCountryTests(TestCase):
    def test_saudi_company_policy_escalates_after_five_years_without_age(self):
        company, *_ = make_company(country="SA", currency="SAR", username="sa_leave_hr")
        policy = leave_policy_for(company)
        self.assertEqual(policy.long_service_years, 5)
        self.assertEqual(policy.long_service_age, 0)
        self.assertEqual(Decimal(policy.long_service_annual_days), Decimal("30.00"))

    def test_egyptian_company_keeps_ten_years_or_fifty(self):
        company, *_ = make_company(country="EG", username="eg_leave_hr")
        policy = leave_policy_for(company)
        self.assertEqual(policy.long_service_years, 10)
        self.assertEqual(policy.long_service_age, 50)
