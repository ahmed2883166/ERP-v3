"""بند ٤٨ — سنة مالية أقدم تُنشأ من الشاشة تمدّ سريان قواعد المرتبات للخلف.

القواعد تُبذر على أقدم سنة موجودة وقت البذر. إنشاء سنة أقدم لاحقًا من
`create_fiscal_year` كان يمدّ السريان، لكن نفس الإنشاء من شاشة السنوات
المالية (ViewSet) لم يكن يفعلها، فتبقى القواعد سارية من سنة البذر وتُرفض
دورات المرتبات في السنة الأقدم.
"""

import datetime
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import FiscalYear
from core.services import create_company_with_setup
from hr.models import PayrollRuleSet
from hr.services import seed_default_ruleset
from modules.services import activate_core_modules


class RulesetBackdateOnApiCreateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة قواعد")
        cls.admin = get_user_model().objects.filter(is_superuser=True).first()
        activate_core_modules(cls.company)
        seed_default_ruleset(cls.company)

    def test_creating_an_older_fiscal_year_from_the_screen_backdates_the_ruleset(self):
        current = FiscalYear.objects.filter(company=self.company).order_by("start_date").first()
        older_start = datetime.date(current.start_date.year - 1, 1, 1)
        client = APIClient()
        client.force_authenticate(user=self.admin)
        resp = client.post(
            "/api/core/fiscal-years/",
            {
                "company": self.company.pk,
                "name": "أقدم",
                "start_date": older_start.isoformat(),
                "end_date": (older_start + datetime.timedelta(days=364)).isoformat(),
            },
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        ruleset = PayrollRuleSet.objects.filter(company=self.company, is_active=True).order_by("effective_from").first()
        self.assertEqual(ruleset.effective_from, older_start)
        # القواعد نفسها لم تتغيّر — التاريخ فقط.
        self.assertTrue(ruleset.configuration)
