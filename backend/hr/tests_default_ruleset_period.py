"""مجموعة قواعد المرتبات الافتراضية تغطي الشهر الجاري (لا تبدأ من اليوم)."""

import datetime

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from hr.services import seed_default_ruleset
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class DefaultRuleSetPeriodTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة مرتبات")
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="hr-admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_default_ruleset_covers_the_current_month(self):
        ruleset, created = seed_default_ruleset(self.company)
        self.assertTrue(created)
        today = timezone.localdate()
        self.assertLessEqual(
            ruleset.effective_from,
            today.replace(day=1),
            "مجموعة القواعد الافتراضية يجب أن تسري من بداية الفترة لا من تاريخ البذر",
        )

    def test_payroll_cycle_for_current_month_can_be_created(self):
        seed_default_ruleset(self.company)
        today = timezone.localdate()
        first = today.replace(day=1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {"period_start": str(first), "period_end": str(last), "payment_date": str(last)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
