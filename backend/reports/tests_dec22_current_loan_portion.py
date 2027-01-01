"""الجزء المتداول من القروض في الميزانية — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #١٣: عند غياب تصنيف صريح كان أي التزام يحتوي اسمه
على «قرض»/«قروض» يُصنَّف غير متداول، فتُصنَّف «قرض قصير الأجل» و«الجزء
المتداول من القروض طويلة الأجل» غير متداولة — ويُشوَّه رأس المال العامل
ونسب السيولة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from reports.services import balance_sheet


class CurrentLoanPortionTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)

    def _liability(self, code, name, amount):
        account = ChartOfAccount.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 30),
            description=f"رصيد {name}",
            lines=[
                {"account": "1000", "debit": Decimal(amount)},
                {"account": account.code, "credit": Decimal(amount)},
            ],
            created_by=self.user,
        )
        return account

    def _section_of(self, code):
        sheet = balance_sheet(self.company, datetime.date(2026, 6, 30))
        for section in sheet["sections"]:
            for line in section["lines"]:
                if line["code"] == code:
                    return section["key"]
        self.fail(f"الحساب {code} غير ظاهر في الميزانية")

    def test_current_portion_of_loans_is_a_current_liability(self):
        self._liability("2251", "قرض قصير الأجل", "1000")
        self._liability("2252", "الجزء المتداول من القروض طويلة الأجل", "2000")
        self._liability("2253", "قرض طويل الأجل", "5000")

        self.assertEqual(self._section_of("2251"), "current_liabilities")
        self.assertEqual(self._section_of("2252"), "current_liabilities")
        self.assertEqual(self._section_of("2253"), "non_current_liabilities")
