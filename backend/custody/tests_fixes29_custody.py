"""fixes29 — دفعة العهد: عكس الصرف بعد عكس التسويات، منع تكرار مرجع الإيصال،
تطابق شركة العهدة، و400 على مرشح موظف غير رقمي."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase, override_settings

from custody.models import Custody, CustodySettlement
from hr.models import Employee
from treasury.models import TreasuryAccount

from .tests import CustodyTestBase, get_account, make_company


class ReverseIssueAfterReversedSettlementsTests(CustodyTestBase):
    def test_reverse_issue_after_all_settlements_reversed(self):
        custody = self._issue(amount="5000")
        resp = self._settle(custody["id"], [self._line("6100", "1000", ref="R-1")])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.post(f"/api/custody/settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/custody/custodies/{custody['id']}/reverse_issue/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Custody.objects.get(pk=custody["id"]).status, Custody.Status.REVERSED)

    def test_reverse_issue_still_refused_with_posted_settlement(self):
        custody = self._issue(amount="5000")
        resp = self._settle(custody["id"], [self._line("6100", "1000", ref="R-2")])
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/custody/custodies/{custody['id']}/reverse_issue/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class ReceiptRefUniquenessTests(CustodyTestBase):
    def test_same_receipt_ref_in_two_settlements_refused(self):
        custody = self._issue(amount="5000")
        resp = self._settle(custody["id"], [self._line("6100", "1000", ref="INV-77")])
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._settle(custody["id"], [self._line("6100", "500", ref="INV-77")])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("INV-77", str(resp.data))

    def test_duplicate_ref_inside_one_settlement_refused(self):
        custody = self._issue(amount="5000")
        lines = [self._line("6100", "1000", ref="DUP"), self._line("6100", "500", ref="DUP")]
        resp = self._settle(custody["id"], lines)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(CustodySettlement.objects.filter(custody_id=custody["id"]).count(), 0)


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodyCompanyMatchingTests(TestCase):
    def test_employee_from_another_company_refused_on_save(self):
        company_a, _branch_a, _user_a, _ = make_company("admin_a")
        company_b, branch_b, _user_b, _ = make_company("admin_b")
        foreign = Employee.objects.create(
            company=company_b,
            code="X1",
            full_name_ar="موظف شركة تانية",
            branch=branch_b,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=company_b.currency,
        )
        cash = TreasuryAccount.objects.create(
            company=company_a,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company_a, "1000"),
        )
        with self.assertRaises(DjangoValidationError):
            Custody.objects.create(
                company=company_a,
                employee=foreign,
                amount=Decimal("1000"),
                purpose="اختبار",
                issue_date=datetime.date(2027, 1, 5),
                treasury_account=cash,
            )


class EmployeeFilterValidationTests(CustodyTestBase):
    def test_non_numeric_employee_filter_is_400(self):
        resp = self.client.get("/api/custody/custodies/", {"employee": "abc"})
        self.assertEqual(resp.status_code, 400, resp.content)
