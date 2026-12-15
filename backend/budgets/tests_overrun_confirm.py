"""تجاوز الموازنة: تأكيد إلزامي قبل الترحيل، وتدقيق وإشعار بعده."""

import datetime
from decimal import Decimal

from django.core import mail
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal, seed_default_chart
from audit.models import AuditLog
from budgets.models import BudgetLine
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BudgetOverrunConfirmTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
            email="manager@example.com",
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, datetime.date.today().year)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("1000")
        )
        self.jan = datetime.date(self.fy.start_date.year, 1, 15)

    def _post(self, amount, **kwargs):
        return post_journal(
            company=self.company,
            entry_date=self.jan,
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
            **kwargs,
        )

    def test_overrun_without_confirm_posts_nothing(self):
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post("1500")
        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["budget_amount"], Decimal("1000.00"))
        self.assertEqual(warning["actual_after"], Decimal("1500.00"))
        self.assertEqual(warning["overrun_amount"], Decimal("500.00"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_within_budget_needs_no_confirm(self):
        self._post("800")
        self.assertFalse(AuditLog.objects.filter(action="confirm_budget_overrun").exists())

    def test_confirmed_overrun_posts_audits_and_notifies(self):
        self._post("800")
        with self.captureOnCommitCallbacks(execute=True):
            self._post("400", confirm_budget_overrun=True)
        audit = AuditLog.objects.get(company=self.company, action="confirm_budget_overrun")
        self.assertEqual(audit.user, self.user)
        self.assertEqual(audit.details["warnings"][0]["actual_after"], "1200.00")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("تجاوز موازنة", mail.outbox[0].subject)

    def test_api_409_then_confirm_header(self):
        body = {
            "company": self.company.pk,
            "entry_date": str(self.jan),
            "description": "مصروف",
            "lines": [
                {"account": self.expense.pk, "debit": "1500", "credit": "0"},
                {"account": self.cash.pk, "debit": "0", "credit": "1500"},
            ],
        }
        resp = self.client.post(
            "/api/accounting/journals/", body, format="json", HTTP_X_CONFIRM_NEGATIVE_TREASURY="true"
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "budget_overrun_confirmation_required")
        resp = self.client.post(
            "/api/accounting/journals/",
            body,
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
            HTTP_X_CONFIRM_BUDGET_OVERRUN="true",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
