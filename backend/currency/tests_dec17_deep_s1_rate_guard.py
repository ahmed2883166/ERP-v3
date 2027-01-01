"""البند ٥ من قسم ١: حارس تعديل سعر الصرف لا يرى إعادة تقييم الخزينة.

`exchange_rate_usage` كان يعدّ صفوف `FxInvoiceRevaluation` وحدها، فإعادة
تقييم الحساب (الخزينة/البنك) — وهي قيد يومية بمصدر `fx_revaluation` بلا
صف في ذلك الجدول — لا تُحتسب، فيُقبل تعديل سعر الصرف بعدها ويغيّر أساس
معاينة رحّلتها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, get_or_create_currency
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from currency.models import ExchangeRate
from currency.services import exchange_rate_usage
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


class ExchangeRateUsageSeesAccountRevaluationTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company = company
        self.user = user
        self.usd = get_or_create_currency("USD")
        self.bank = get_account(company, "1010")
        self.gain = get_account(company, "4720")
        self.rate = ExchangeRate.objects.create(
            company=company, currency=self.usd, rate_date=datetime.date(2026, 12, 31), rate=Decimal("52")
        )

    def test_account_revaluation_counts_as_rate_usage(self):
        self.assertEqual(exchange_rate_usage(self.rate)["revaluations"], 0)
        # إعادة تقييم حساب (قيد يومية بمصدر fx_revaluation) — كما تُرحّلها
        # الخزينة — بتاريخ يساوي تاريخ السعر.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 12, 31),
            description="فروق عملة غير محققة على أرصدة الخزينة",
            lines=[
                {"account": self.bank, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": self.gain, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            source_type="fx_revaluation",
            created_by=self.user,
        )
        usage = exchange_rate_usage(self.rate)
        self.assertGreaterEqual(usage["revaluations"], 1)
