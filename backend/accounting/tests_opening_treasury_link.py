"""ازدواج الرصيد الافتتاحي: حساب دليل مرتبط بخزينة (لا 1000/1010) كان
يُقبل في القيد الافتتاحي العام بعد ترحيل رصيده من شاشة الخزينة فيتضاعف."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalLine
from accounting.opening import opening_entry_status, post_opening_entry
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening


def _balance(company, code):
    account = ChartOfAccount.objects.get(company=company, code=code)
    agg = JournalLine.objects.filter(account=account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))


class TreasuryLinkedAccountOpeningTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()

        self.custom = ChartOfAccount.objects.create(
            company=self.company, code="1025", name_ar="بنك مخصص", kind=ChartOfAccount.Kind.ASSET
        )
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مخصص",
            kind=TreasuryAccount.Kind.BANK,
            account=self.custom,
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        self.opening_entry = post_treasury_opening(self.treasury, entry_date=self.today)
        self.assertEqual(_balance(self.company, "1025"), Decimal("50000.00"))

    def test_treasury_opening_posted_once_for_custom_account(self):
        self.assertIsNotNone(self.opening_entry)
        self.assertEqual(_balance(self.company, "3100"), Decimal("-50000.00"))

    def test_general_opening_refuses_treasury_linked_account(self):
        with self.assertRaises(ValueError) as ctx:
            post_opening_entry(
                self.company,
                [
                    {"account": "1025", "debit": Decimal("50000"), "credit": Decimal("0")},
                    {"account": "3100", "debit": Decimal("0"), "credit": Decimal("50000")},
                ],
                self.today,
            )
        message = str(ctx.exception)
        self.assertIn("1025", message)
        self.assertIn("خزينة", message)
        self.assertIn("بنك مخصص", message)
        # الرصيد لم يتضاعف ولم يُرحَّل قيد ثانٍ.
        self.assertEqual(_balance(self.company, "1025"), Decimal("50000.00"))
        self.assertEqual(_balance(self.company, "3100"), Decimal("-50000.00"))

    def test_status_lists_linked_custom_code_as_excluded(self):
        status = opening_entry_status(self.company)
        self.assertIn("1025", status["excluded_codes"])
        self.assertIn("1000", status["excluded_codes"])
        self.assertIn("1100", status["excluded_codes"])
        self.assertEqual(status["covered"]["treasury_opening"], "50000.00")

    def test_api_refuses_linked_account_with_arabic_message(self):
        roles = seed_default_roles(self.company)
        user = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(self.today),
                "lines": [
                    {"account": "1025", "debit": "50000", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "50000"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خزينة", resp.data["detail"])
        self.assertEqual(_balance(self.company, "1025"), Decimal("50000.00"))

    def test_general_opening_still_accepts_normal_accounts(self):
        entry = post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            self.today,
        )
        self.assertIsNotNone(entry)
        self.assertEqual(_balance(self.company, "1200"), Decimal("10000.00"))
        # رصيد الخزينة المخصص بقي 50,000 لا 60,000.
        self.assertEqual(_balance(self.company, "1025"), Decimal("50000.00"))

    def test_api_refuses_line_without_valid_account(self):
        """سطر بحساب غير صالح كان يُسقَط بصمت فيُرحَّل القيد ناقصًا."""
        roles = seed_default_roles(self.company)
        user = User.objects.create_user(
            username="admin2",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(self.today),
                "lines": [
                    {"account": "1200", "debit": "1000", "credit": "0"},
                    {"account": None, "debit": "0", "credit": "1000"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("السطر 2", resp.data["detail"])
        # لم يُرحَّل قيد ناقص: المخزون ما زال صفرًا.
        self.assertEqual(_balance(self.company, "1200"), Decimal("0"))

    def test_api_refuses_unknown_account_code_with_line_number(self):
        roles = seed_default_roles(self.company)
        user = User.objects.create_user(
            username="admin3",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(
            "/api/accounting/opening-entry/",
            {
                "company": self.company.pk,
                "entry_date": str(self.today),
                "lines": [
                    {"account": "9999", "debit": "10", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "10"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("السطر 1", resp.data["detail"])

    def test_standard_cash_account_still_refused(self):
        with self.assertRaises(ValueError) as ctx:
            post_opening_entry(
                self.company,
                [
                    {"account": "1000", "debit": Decimal("100"), "credit": Decimal("0")},
                    {"account": "3100", "debit": Decimal("0"), "credit": Decimal("100")},
                ],
                self.today,
            )
        self.assertIn("1000", str(ctx.exception))
