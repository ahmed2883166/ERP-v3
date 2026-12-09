"""عزل الفروع في صناديق النثريات.

الصندوق لا يحمل عمود فرع: فرعه فرع حساب التمويل الذي جاء منه نقد
الصندوق، ويُشترط أن يكون أمين الصندوق على الفرع نفسه عند الإنشاء
والتسليم، وحساب الخزينة على الفرع نفسه عند إعادة التعبئة والإغلاق.
مستخدم محدود بفرع لا يقرأ ولا يصرف ولا يجرد ولا يسوّي ولا يسلّم ولا
يغلق صندوق فرع آخر، والاستخدام داخل الفرع نفسه يبقى كما كان.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from core.services import create_fiscal_year
from hr.models import Employee
from hr.services import assign_default_components
from permissions.services import assign_role
from petty_cash.models import PettyCashCount, PettyCashCustodianHandover, PettyCashExpense, PettyCashSettlement
from petty_cash.services import add_expense, create_fund, settle_fund
from petty_cash.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class PettyCashBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.cash_main = self._treasury("خزينة الفرع الرئيسي", self.branch)
        self.cash_second = self._treasury("خزينة الفرع الثاني", self.branch2)
        self.emp_main = self._employee("PM1", self.branch)
        self.emp_main2 = self._employee("PM2", self.branch)
        self.emp_second = self._employee("PS2", self.branch2)
        # محاسب محدود بفرع واحد (بلا صلاحية «كل الفروع»).
        self.branch_user = User.objects.create_user(
            username="acc-petty", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.branch_user, self.roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        # صندوقا الفرعين يُنشآن بلا نطاق فرع (مدير الشركة / branch:all).
        self.fund_main = self._fund("صندوق الفرع الرئيسي", "PCM", self.emp_main, self.cash_main)
        self.fund_second = self._fund("صندوق الفرع الثاني", "PCS", self.emp_second, self.cash_second)

    def _treasury(self, name, branch):
        account = TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2027, 1, 1),
            description="تمويل الخزينة",
        )
        return account

    def _employee(self, code, branch):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(employee)
        return employee

    def _fund(self, name, code, custodian, treasury, branch=None):
        return create_fund(
            company=self.company,
            name=name,
            code=code,
            custodian=custodian,
            approved_amount="10000",
            initial_funding_amount="10000",
            funding_treasury_account=treasury,
            funding_date=datetime.date(2027, 1, 5),
            created_by=self.admin,
            branch=branch,
        )

    def _expense(self, fund, amount="2000", branch=None):
        return add_expense(
            fund,
            expense_account=get_account(self.company, "6000"),
            amount=amount,
            description="مشتريات مكتبية",
            receipt_ref="إيصال 1",
            expense_date=datetime.date(2027, 1, 10),
            created_by=self.admin,
            branch=branch,
        )

    def _fund_body(self, custodian, treasury, code="PCN"):
        return {
            "name": "صندوق جديد",
            "code": code,
            "custodian": custodian.pk,
            "approved_amount": "5000",
            "initial_funding_amount": "5000",
            "funding_treasury_account": treasury.pk,
            "funding_date": "2027-02-01",
        }

    def _as_branch_user(self):
        self.client.force_authenticate(user=self.branch_user)

    # ---- قراءة ----------------------------------------------------------

    def test_fund_list_shows_only_own_branch(self):
        self._as_branch_user()
        resp = self.client.get("/api/petty_cash/funds/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in rows(resp)}, {self.fund_main.pk})

    def test_all_branches_holder_sees_both(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/petty_cash/funds/", format="json", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in rows(resp)}, {self.fund_main.pk, self.fund_second.pk})

    def test_fund_retrieve_other_branch_is_not_found(self):
        self._as_branch_user()
        resp = self.client.get(f"/api/petty_cash/funds/{self.fund_second.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_child_lists_are_scoped(self):
        self.client.force_authenticate(user=self.admin)
        expense = self._expense(self.fund_second)
        settle_fund(
            self.fund_second,
            treasury_account=self.cash_second,
            settlement_date=datetime.date(2027, 1, 15),
            created_by=self.admin,
        )
        self._as_branch_user()
        for url, expected in (
            ("/api/petty_cash/expenses/", set()),
            ("/api/petty_cash/settlements/", set()),
            ("/api/petty_cash/counts/", set()),
            ("/api/petty_cash/handovers/", set()),
        ):
            resp = self.client.get(url, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertEqual({row["id"] for row in rows(resp)}, expected, url)
        # ولا يظهر مصروف الصندوق نفسه في قائمة فرع آخر.
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/petty_cash/expenses/", format="json", HTTP_X_BRANCH="all")
        self.assertEqual({row["id"] for row in rows(resp)}, {expense.pk})

    # ---- كتابة ----------------------------------------------------------

    def test_expense_other_branch_fund_is_not_found(self):
        self._as_branch_user()
        body = {
            "expense_account": get_account(self.company, "6000").pk,
            "amount": "1000",
            "description": "محاولة",
            "receipt_ref": "إيصال",
            "expense_date": "2027-01-11",
        }
        resp = self.client.post(f"/api/petty_cash/funds/{self.fund_second.pk}/expense/", body, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(PettyCashExpense.objects.filter(fund=self.fund_second).exists())

    def test_count_other_branch_fund_is_not_found(self):
        self._as_branch_user()
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_second.pk}/count/",
            {"counted_amount": "10000", "count_date": "2027-01-12"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(PettyCashCount.objects.filter(fund=self.fund_second).exists())

    def test_settle_other_branch_fund_is_not_found(self):
        self.client.force_authenticate(user=self.admin)
        self._expense(self.fund_second)
        self._as_branch_user()
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_second.pk}/settle/",
            {"treasury_account": self.cash_main.pk, "settlement_date": "2027-01-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(PettyCashSettlement.objects.filter(fund=self.fund_second).exists())

    def test_handover_other_branch_fund_is_not_found(self):
        self._as_branch_user()
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_second.pk}/handover/",
            {"to_employee": self.emp_main2.pk, "counted_amount": "10000", "handover_date": "2027-01-18"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(PettyCashCustodianHandover.objects.filter(fund=self.fund_second).exists())

    def test_close_other_branch_fund_is_not_found(self):
        self._as_branch_user()
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_second.pk}/close/",
            {"treasury_account": self.cash_main.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.fund_second.refresh_from_db()
        self.assertEqual(self.fund_second.status, self.fund_second.Status.ACTIVE)

    def test_reverse_expense_other_branch_is_not_found(self):
        expense = self._expense(self.fund_second)
        self._as_branch_user()
        resp = self.client.post(f"/api/petty_cash/expenses/{expense.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        expense.refresh_from_db()
        self.assertEqual(expense.status, PettyCashExpense.Status.POSTED)

    def test_reverse_settlement_other_branch_is_not_found(self):
        self._expense(self.fund_second)
        settlement = settle_fund(
            self.fund_second,
            treasury_account=self.cash_second,
            settlement_date=datetime.date(2027, 1, 15),
            created_by=self.admin,
        )
        self._as_branch_user()
        resp = self.client.post(f"/api/petty_cash/settlements/{settlement.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, PettyCashSettlement.Status.POSTED)

    def test_create_fund_with_other_branch_custodian_refused(self):
        self._as_branch_user()
        resp = self.client.post(
            "/api/petty_cash/funds/", self._fund_body(self.emp_second, self.cash_main), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_create_fund_with_other_branch_treasury_refused(self):
        self._as_branch_user()
        resp = self.client.post(
            "/api/petty_cash/funds/", self._fund_body(self.emp_main2, self.cash_second), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_create_fund_refuses_custodian_from_another_branch(self):
        # الخدمة نفسها: أمين فرع آخر مع حساب تمويل فرع آخر — بلا نطاق فرع.
        with self.assertRaises(ValidationError):
            self._fund("مختلط", "PCMX", self.emp_main, self.cash_second)

    def test_handover_refuses_new_custodian_from_another_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/handover/",
            {"to_employee": self.emp_second.pk, "counted_amount": "10000", "handover_date": "2027-01-18"},
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PettyCashCustodianHandover.objects.filter(fund=self.fund_main).exists())

    def test_settle_refuses_treasury_from_another_branch(self):
        self.client.force_authenticate(user=self.admin)
        self._expense(self.fund_main)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/settle/",
            {"treasury_account": self.cash_second.pk, "settlement_date": "2027-01-15"},
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PettyCashSettlement.objects.filter(fund=self.fund_main).exists())

    def test_close_refuses_treasury_from_another_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/close/",
            {"treasury_account": self.cash_second.pk},
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.fund_main.refresh_from_db()
        self.assertEqual(self.fund_main.status, self.fund_main.Status.ACTIVE)

    # ---- الاستخدام الطبيعي داخل الفرع --------------------------------

    def test_same_branch_expense_count_settle_handover_close_work(self):
        self._as_branch_user()
        expense = {
            "expense_account": get_account(self.company, "6000").pk,
            "amount": "2000",
            "description": "أدوات مكتبية",
            "receipt_ref": "إيصال 9",
            "expense_date": "2027-01-10",
        }
        resp = self.client.post(f"/api/petty_cash/funds/{self.fund_main.pk}/expense/", expense, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/count/",
            {"counted_amount": "8000", "count_date": "2027-01-11"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/settle/",
            {"treasury_account": self.cash_main.pk, "settlement_date": "2027-01-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/handover/",
            {"to_employee": self.emp_main2.pk, "counted_amount": "10000", "handover_date": "2027-01-18"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/close/",
            {"treasury_account": self.cash_main.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CLOSED")

    def test_create_fund_in_own_branch_works(self):
        self._as_branch_user()
        resp = self.client.post(
            "/api/petty_cash/funds/", self._fund_body(self.emp_main2, self.cash_main), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "ACTIVE")

    # ---- شركة أخرى ------------------------------------------------------

    def test_other_company_is_denied(self):
        other_company, other_branch, _admin_b, other_roles = make_company(username="admin_b")
        outsider = User.objects.create_user(
            username="acc-other-pc", password="x", role=User.Role.ACCOUNTANT, company=other_company, branch=other_branch
        )
        assign_role(outsider, other_roles["accountant"], other_company, other_branch)
        self.client.force_authenticate(user=outsider)
        resp = self.client.get("/api/petty_cash/funds/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(rows(resp), [])
        resp = self.client.get(f"/api/petty_cash/funds/{self.fund_main.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(
            f"/api/petty_cash/funds/{self.fund_main.pk}/expense/",
            {
                "expense_account": get_account(other_company, "6000").pk,
                "amount": "100",
                "description": "x",
                "receipt_ref": "y",
                "expense_date": "2027-01-11",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
