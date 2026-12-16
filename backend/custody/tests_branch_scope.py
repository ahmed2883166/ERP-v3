"""عزل الفروع في العهد.

العهدة لا تحمل عمود فرع: فرعها فرع الموظف المسلَّمة له، ويُشترط أن يكون
حساب الخزينة على الفرع نفسه — فلا تمسّ عهدة واحدة فرعين (قيد الصرف
على فرع الخزينة وقيد التسوية على فرع الموظف). مستخدم محدود بفرع لا
يقرأ ولا يصرف ولا يسوّي ولا يعكس عهدة فرع آخر، والاستخدام داخل الفرع
نفسه يبقى كما كان.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from core.services import create_fiscal_year
from custody.models import Custody, CustodySettlement
from custody.services import issue_custody
from custody.tests import make_company
from hr.models import Employee
from hr.services import assign_default_components
from permissions.services import assign_role
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodyBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.cash_main = self._treasury("خزينة الفرع الرئيسي", self.branch)
        self.cash_second = self._treasury("خزينة الفرع الثاني", self.branch2)
        self.emp_main = self._employee("BM1", self.branch)
        self.emp_main2 = self._employee("BM3", self.branch)
        self.emp_second = self._employee("BS2", self.branch2)
        # محاسب محدود بفرع واحد (بلا صلاحية «كل الفروع»).
        self.branch_user = User.objects.create_user(
            username="acc-custody", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.branch_user, self.roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        # سجلات الفرعين تُنشأ بلا نطاق فرع (مدير الشركة / branch:all).
        self.custody_main = self._issue(self.emp_main, self.cash_main)
        self.custody_second = self._issue(self.emp_second, self.cash_second)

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

    def _issue(self, employee, treasury, amount="5000", date="2027-01-05", branch=None):
        return issue_custody(
            company=self.company,
            employee=employee,
            amount=amount,
            purpose="مشتريات مكتبية",
            treasury_account=treasury,
            issue_date=datetime.date.fromisoformat(date),
            created_by=self.admin,
            branch=branch,
        )

    def _body(self, employee, treasury, amount="1000"):
        return {
            "employee": employee.pk,
            "amount": amount,
            "purpose": "عهدة فرع",
            "treasury_account": treasury.pk,
            "issue_date": "2027-02-01",
        }

    def _settle_body(self, treasury, amount="1000", returned="0"):
        return {
            "lines": [
                {
                    "expense_account": get_account(self.company, "6000").pk,
                    "amount": amount,
                    "receipt_ref": "إيصال 1",
                }
            ],
            "returned_amount": returned,
            "treasury_account": treasury.pk,
            "settlement_date": "2027-01-20",
        }

    def _as_branch_user(self):
        self.client.force_authenticate(user=self.branch_user)

    # ---- قراءة ----------------------------------------------------------

    def test_list_shows_only_own_branch(self):
        self._as_branch_user()
        resp = self.client.get("/api/custody/custodies/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in rows(resp)}, {self.custody_main.pk})

    def test_all_branches_holder_sees_both(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/custody/custodies/", format="json", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in rows(resp)}, {self.custody_main.pk, self.custody_second.pk})

    def test_retrieve_other_branch_is_not_found(self):
        self._as_branch_user()
        resp = self.client.get(f"/api/custody/custodies/{self.custody_second.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_settlement_list_is_scoped(self):
        self.client.force_authenticate(user=self.admin)
        self.client.post(
            f"/api/custody/custodies/{self.custody_second.pk}/settle/",
            self._settle_body(self.cash_second),
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(CustodySettlement.objects.filter(custody=self.custody_second).count(), 1)
        self._as_branch_user()
        resp = self.client.get("/api/custody/settlements/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(rows(resp), [])

    # ---- كتابة ----------------------------------------------------------

    def test_create_for_other_branch_employee_refused(self):
        self._as_branch_user()
        resp = self.client.post("/api/custody/custodies/", self._body(self.emp_second, self.cash_second), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Custody.objects.filter(employee=self.emp_second).count(), 1)

    def test_create_with_other_branch_treasury_refused(self):
        self._as_branch_user()
        resp = self.client.post("/api/custody/custodies/", self._body(self.emp_main, self.cash_second), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_other_branch_custody_is_not_found(self):
        self._as_branch_user()
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_second.pk}/settle/",
            self._settle_body(self.cash_main),
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertFalse(CustodySettlement.objects.filter(custody=self.custody_second).exists())

    def test_reverse_issue_other_branch_is_not_found(self):
        self._as_branch_user()
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_second.pk}/reverse_issue/",
            {"reversal_date": "2027-02-02"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.custody_second.refresh_from_db()
        self.assertEqual(self.custody_second.status, Custody.Status.OPEN)

    def test_reverse_settlement_other_branch_is_not_found(self):
        settlement = CustodySettlement.objects.create(
            custody=self.custody_second,
            company=self.company,
            settlement_date=datetime.date(2027, 1, 20),
            covered_expense=Decimal("1000"),
            returned_amount=Decimal("0"),
        )
        self._as_branch_user()
        resp = self.client.post(
            f"/api/custody/settlements/{settlement.pk}/reverse/", {"reversal_date": "2027-01-21"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, CustodySettlement.Status.POSTED)

    # ---- فرع واحد لكل عهدة (الخدمة، لا الواجهة فقط) ----------------------

    def test_issue_refuses_treasury_from_another_branch(self):
        # بلا نطاق فرع (مدير الشركة): الفحص على تطابق فرعي الموظف والخزينة.
        with self.assertRaises(ValidationError):
            self._issue(self.emp_main, self.cash_second, amount="700")

    def test_settle_refuses_return_treasury_from_another_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_main.pk}/settle/",
            self._settle_body(self.cash_second, amount="1000", returned="500"),
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(CustodySettlement.objects.filter(custody=self.custody_main).exists())

    def test_settlement_and_return_land_on_one_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_main.pk}/settle/",
            self._settle_body(self.cash_main, amount="1000", returned="500"),
            format="json",
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = CustodySettlement.objects.get(pk=resp.data["id"])
        self.assertEqual(settlement.expense_journal.branch_id, self.branch.pk)
        self.assertEqual(settlement.return_transaction.journal_entry.branch_id, self.branch.pk)

    # ---- الاستخدام الطبيعي داخل الفرع --------------------------------

    def test_same_branch_issue_settle_and_reverse_still_work(self):
        self._as_branch_user()
        resp = self.client.post("/api/custody/custodies/", self._body(self.emp_main2, self.cash_main), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], Custody.Status.OPEN)
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_main.pk}/settle/",
            self._settle_body(self.cash_main, amount="3000", returned="2000"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["covered_expense"], "3000.00")
        settlement_id = resp.data["id"]
        resp = self.client.get("/api/custody/settlements/", format="json")
        self.assertEqual({row["id"] for row in rows(resp)}, {settlement_id})
        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/", {"reversal_date": "2027-01-25"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], CustodySettlement.Status.REVERSED)

    def test_same_branch_issue_and_reverse_issue_work(self):
        self._as_branch_user()
        custody = self._issue(self.emp_main2, self.cash_main, amount="800", branch=self.branch)
        resp = self.client.post(
            f"/api/custody/custodies/{custody.pk}/reverse_issue/", {"reversal_date": "2027-02-03"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], Custody.Status.REVERSED)

    # ---- شركة أخرى ------------------------------------------------------

    def test_other_company_is_denied(self):
        other_company, other_branch, _admin_b, other_roles = make_company(username="admin_b")
        outsider = User.objects.create_user(
            username="acc-other", password="x", role=User.Role.ACCOUNTANT, company=other_company, branch=other_branch
        )
        assign_role(outsider, other_roles["accountant"], other_company, other_branch)
        self.client.force_authenticate(user=outsider)
        resp = self.client.get("/api/custody/custodies/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(rows(resp), [])
        resp = self.client.get(f"/api/custody/custodies/{self.custody_main.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(
            f"/api/custody/custodies/{self.custody_main.pk}/settle/",
            self._settle_body(self.cash_main),
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content)
