"""عهدة: الصرف والتسوية يمران بمسلسل.

كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو صفري يصل إلى الخدمة،
وسطر تسوية بحساب من شركة أخرى يمرّ، وحقل مجهول لا يُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from custody.models import Custody
from hr.models import Employee
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodyPayloadTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة عهد")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="custody_admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            company=self.company,
            code="E1",
            full_name_ar="موظف عهدة",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="الخزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        # تمويل الخزينة أولًا: صرف عهدة من رصيد صفر يردّ 409
        # (negative_treasury_confirmation_required) لا 201.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=datetime.date.today(),
            description="تمويل الخزينة",
            created_by=self.user,
        )

    def _issue(self, **overrides):
        body = {
            "employee": self.employee.pk,
            "treasury_account": self.treasury.pk,
            "amount": "500",
            "purpose": "مصروفات تشغيل",
            "issue_date": str(datetime.date.today()),
        }
        body.update(overrides)
        return self.client.post("/api/custody/custodies/", body, format="json")

    def test_issue_with_valid_payload(self):
        resp = self._issue()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Custody.objects.get(pk=resp.data["id"]).amount, Decimal("500"))

    def test_unknown_field_is_refused(self):
        resp = self._issue(bogus="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_zero_amount_is_refused(self):
        resp = self._issue(amount="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_non_numeric_amount_is_refused(self):
        resp = self._issue(amount="خمسمية")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_settlement_without_lines_or_return_is_refused(self):
        custody_id = self._issue().data["id"]
        resp = self.client.post(
            f"/api/custody/custodies/{custody_id}/settle/",
            {"lines": [], "returned_amount": ""},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("lines", resp.data)

    def test_settlement_with_expense_line_is_accepted(self):
        custody_id = self._issue().data["id"]
        expense = get_account(self.company, "6100")
        resp = self.client.post(
            f"/api/custody/custodies/{custody_id}/settle/",
            {
                "lines": [{"expense_account": expense.pk, "amount": "200", "receipt_ref": "R-1"}],
                "returned_amount": "300",
                "treasury_account": self.treasury.pk,
                "settlement_date": str(datetime.date.today()),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_settlement_line_with_unknown_field_is_refused(self):
        """«ملاحظة» السطر لا عمود لها في الموديل: تُرفض بدل أن تضيع بصمت."""
        custody_id = self._issue().data["id"]
        expense = get_account(self.company, "6100")
        resp = self.client.post(
            f"/api/custody/custodies/{custody_id}/settle/",
            {
                "lines": [{"expense_account": expense.pk, "amount": "200", "receipt_ref": "R-1", "note": "ملاحظة"}],
                "returned_amount": "0",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("lines", resp.data)
