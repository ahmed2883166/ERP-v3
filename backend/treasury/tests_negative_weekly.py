"""تقرير أسبوعي بالحركات السالبة المؤكدة ومن أكّدها (من التدقيق)."""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.services import weekly_negative_treasury_report


class NegativeWeeklyReportTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=branch
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = get_account(self.company, "1000")
        self.expense = get_account(self.company, "6000")

    def test_weekly_report_lists_confirmer_and_excludes_old(self):
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="صرف سالب",
            lines=[
                {"account": self.expense, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        old = AuditLog.objects.create(
            company=self.company,
            user=self.user,
            action="confirm_negative_treasury",
            resource_type="journal_entry",
            label="JE-OLD",
            details={"warnings": [{"account_code": "1000", "resulting_balance": "-1.00"}]},
        )
        # سجل التدقيق غير قابل للتعديل عبر ORM — تأريخ قديم بـSQL خام للاختبار فقط.
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE audit_auditlog SET created_at = %s WHERE id = %s",
                [timezone.now() - datetime.timedelta(days=10), old.pk],
            )

        report = weekly_negative_treasury_report(self.company)
        self.assertEqual(report["count"], 1)
        row = report["rows"][0]
        self.assertEqual(row["confirmed_by"], "admin")
        self.assertEqual(Decimal(row["resulting_balance"]), Decimal("-500.00"))

        resp = self.client.get("/api/treasury/transactions/negative-weekly/", {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1)
