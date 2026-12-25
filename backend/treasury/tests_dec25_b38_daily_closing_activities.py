"""ب38 (بند ٦٢): الإقفال اليومي للخزينة موجود في كل نشاط.

التقرير قال إن مسار `/api/treasury/daily-closings/` يرد 200 في نقل
ومقاولات وخدمات، و404 في مطعم وخارجي. الفحص يقول إن الراوت مسجّل بلا شرط
و`TreasuryDailyClosingViewSet` موديول نواة بلا حارس نشاط — فالاختبار يثبت
ذلك تنفيذيًا في النشاطين المذكورين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class DailyClosingPerActivityTests(TestCase):
    def _company_with_activity(self, code, name):
        company = create_company_with_setup(name=name)
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, code)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        account = TreasuryAccount.objects.create(
            company=company,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
            branch=branch,
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        user = User.objects.create_user(
            username=f"admin-{code}",
            password="pass12345",
            role=User.Role.ADMIN,
            company=company,
            branch=branch,
        )
        assign_role(user, roles["admin"], company, branch)
        client = APIClient()
        client.force_authenticate(user=user)
        return company, account, client

    def _assert_closing_available(self, code, name):
        company, account, client = self._company_with_activity(code, name)
        response = client.get(f"/api/treasury/daily-closings/?treasury_account={account.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        # ومعاينة اليوم تعمل كذلك (المسار اللي بتقراه الشاشة).
        preview = client.get(
            f"/api/treasury/daily-closings/preview/?treasury_account={account.pk}&date={datetime.date(2026, 12, 20)}"
        )
        self.assertEqual(preview.status_code, 200, preview.content)

    def test_restaurant_company_has_the_daily_closing_endpoint(self):
        self._assert_closing_available("restaurant", "مطعم الإقفال")

    def test_foreigntrade_company_has_the_daily_closing_endpoint(self):
        self._assert_closing_available("foreigntrade", "خارجي الإقفال")
