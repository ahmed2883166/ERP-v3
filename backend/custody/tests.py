"""اختبارات العهد: الصرف والتسوية (بما فيها المصروف الزائد مستحقًا للموظف)
والمرتجع والعكس — مع تأكيد القيود حسابًا بحساب.

كل الأرقام محسوبة يدويًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import (
    effective_journal_lines,
    get_account,
    get_or_create_account,
    seed_default_chart,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from custody.models import Custody


def make_company(username="admin"):
    # اسم الشركة فريد (قيد وحدة على الاسم): مساعد الاختبار يُنادى أكثر من
    # مرة في الاختبار نفسه لشركتين، فيحمل الاسم معرّف المستخدم.
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_user(company, branch, username, role_name, roles):
    user = User.objects.create_user(username=username, password="x", role=User.Role.HR, company=company, branch=branch)
    assign_role(user, roles[role_name], company, branch)
    return user


def gl_balance(company, code):
    """رصيد حساب (مدين − دائن) من القيود الفعّالة (مرحّلة + معكوسة)."""
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class CustodyTestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self._fund("100000")
        self.emp = self._employee("E001")
        self.emp2 = self._employee("E002")

    def _fund(self, amount):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            # تمويل الصندوق في تاريخ سابق لكل صرف في الاختبارات: تاريخ
            # ثابت في المستقبل كان يترك الصندوق سالبًا عند أول صرف.
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )

    def _employee(self, code):
        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(employee)
        return employee

    def _issue(self, employee=None, amount="5000", date="2027-01-05"):
        body = {
            "employee": (employee or self.emp).pk,
            "amount": amount,
            "purpose": "مشتريات مكتبية",
            "treasury_account": self.cash.pk,
            "issue_date": date,
        }
        resp = self.client.post("/api/custody/custodies/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _settle(self, custody_id, lines, returned="0", date="2027-01-20"):
        body = {"lines": lines, "returned_amount": returned, "treasury_account": self.cash.pk, "settlement_date": date}
        return self.client.post(f"/api/custody/custodies/{custody_id}/settle/", body, format="json")

    def _line(self, code, amount, ref="إيصال 1"):
        return {"expense_account": get_account(self.company, code).pk, "amount": amount, "receipt_ref": ref}


class CustodyIssueTests(CustodyTestBase):
    def test_issue_posts_journal(self):
        data = self._issue(amount="5000")
        self.assertEqual(data["status"], "OPEN")
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("5000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("95000"))
        cash = TreasuryAccount.objects.get(pk=self.cash.pk)
        self.assertEqual(cash.current_balance, Decimal("95000"))

    def test_second_open_custody_refused(self):
        self._issue()
        resp = self.client.post(
            "/api/custody/custodies/",
            {
                "employee": self.emp.pk,
                "amount": "1000",
                "purpose": "أخرى",
                "treasury_account": self.cash.pk,
                "issue_date": "2027-01-06",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # موظف آخر مسموح.
        self._issue(employee=self.emp2, amount="1000")

    def test_issue_insufficient_treasury_refused(self):
        resp = self.client.post(
            "/api/custody/custodies/",
            {
                "employee": self.emp.pk,
                "amount": "200000",
                "purpose": "كبيرة",
                "treasury_account": self.cash.pk,
                "issue_date": "2027-01-05",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")

    def test_reverse_issue_restores(self):
        data = self._issue(amount="5000")
        resp = self.client.post(
            f"/api/custody/custodies/{data['id']}/reverse_issue/", {"reversal_date": "2027-01-06"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))
        # السجل لا يُحذف: يبقى REVERSED مربوطًا بحركة/قيد العكس.
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertIsNotNone(resp.data["reversal_transaction"])
        self.assertIsNotNone(resp.data["reversal_journal"])
        detail = self.client.get(f"/api/custody/custodies/{data['id']}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.data["status"], "REVERSED")
        self.assertEqual(detail.data["remaining_balance"], "0.00")
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.reversal_transaction.kind, TreasuryTransaction.Kind.RECEIPT)
        self.assertEqual(custody.reversal_transaction.amount, Decimal("5000"))
        self.assertEqual(custody.reversal_journal_id, custody.reversal_transaction.journal_entry_id)
        # عكس ثانٍ وتسوية المعكوسة مرفوضان، وعهدة جديدة لنفس الموظف مسموحة.
        resp2 = self.client.post(f"/api/custody/custodies/{data['id']}/reverse_issue/", {}, format="json")
        self.assertEqual(resp2.status_code, 400, resp2.content)
        self.assertEqual(self._settle(data["id"], [self._line("6000", "100")]).status_code, 400)
        self._issue(amount="1000")

    def test_chart_has_1160_and_backfill(self):
        self.assertTrue(get_account(self.company, "1160").name_ar == "عهد الموظفين")
        # شركة قديمة بلا الحساب: get_or_create_account يعيد إنشاءه.
        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="1160").delete()
        account = get_or_create_account(self.company, "1160")
        self.assertEqual(account.name_ar, "عهد الموظفين")
        self.assertEqual(account.kind, "asset")

    def test_viewer_cannot_issue(self):
        viewer = make_user(self.company, self.branch, "viewer1", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(
            "/api/custody/custodies/",
            {
                "employee": self.emp.pk,
                "amount": "1000",
                "purpose": "x",
                "treasury_account": self.cash.pk,
                "issue_date": "2027-01-05",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)


class CustodySettleTests(CustodyTestBase):
    def test_settle_full_with_return_closes(self):
        data = self._issue(amount="5000")
        resp = self._settle(
            data["id"],
            [
                self._line("6000", "3000", "إيصال أ"),
                self._line("6100", "1000", "إيصال ب"),
            ],
            returned="1000",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["covered_expense"], "4000.00")
        self.assertEqual(resp.data["payable_amount"], "0.00")
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "6100"), Decimal("1000"))
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("96000"))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.remaining_balance, Decimal("0"))

    def test_settle_partial_stays_open(self):
        data = self._issue(amount="5000")
        resp = self._settle(data["id"], [self._line("6000", "2000")])
        self.assertEqual(resp.status_code, 201, resp.content)
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)
        self.assertEqual(custody.remaining_balance, Decimal("3000"))

    def test_settle_overspend_becomes_payable(self):
        data = self._issue(amount="1000")
        resp = self._settle(data["id"], [self._line("6000", "1500")])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["covered_expense"], "1000.00")
        self.assertEqual(resp.data["payable_amount"], "500.00")
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("1500"))
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        # 2200 دائن 500 → الرصيد (مدين − دائن) = −500.
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("-500"))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.payable_to_employee, Decimal("500"))

    def test_settle_expenses_plus_return_above_custody_is_payable(self):
        # مصروف 600 + مرتجع 500 على عهدة 1000: المغطى 500 والباقي
        # من المصروف (100) مستحق للموظف — مسموح لأن المصروف موثق.
        data = self._issue(amount="1000")
        resp = self._settle(data["id"], [self._line("6000", "600")], returned="500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["covered_expense"], "500.00")
        self.assertEqual(resp.data["payable_amount"], "100.00")
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("-100"))

    def test_over_settlement_refused(self):
        # مرتجع أكبر من المتبقي مرفوض.
        data = self._issue(amount="1000")
        resp = self._settle(data["id"], [self._line("6000", "600")], returned="1500")
        self.assertEqual(resp.status_code, 400, resp.content)
        # تسوية فارغة مرفوضة.
        resp2 = self._settle(data["id"], [], returned="0")
        self.assertEqual(resp2.status_code, 400, resp2.content)

    def test_settle_closed_refused(self):
        data = self._issue(amount="1000")
        self._settle(data["id"], [self._line("6000", "1000")])
        resp = self._settle(data["id"], [self._line("6000", "100")])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_requires_receipt_ref(self):
        data = self._issue(amount="1000")
        line = self._line("6000", "500", "")
        resp = self._settle(data["id"], [line])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_non_expense_account_refused(self):
        data = self._issue(amount="1000")
        line = self._line("1100", "500", "إيصال")
        resp = self._settle(data["id"], [line])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_settlement_restores(self):
        data = self._issue(amount="5000")
        settle = self._settle(data["id"], [self._line("6000", "2000")], returned="500")
        self.assertEqual(settle.status_code, 201, settle.content)
        settlement_id = settle.data["id"]
        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/", {"reversal_date": "2027-01-21"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        # اتفاق الأرصدة بعد إصلاح العكس: قيد المصروف الأصلي يبقى داخلًا
        # في الأرصدة وقيد العكس يلغيه — المصروف 0، والعهدة تعود إلى
        # رصيد ما قبل التسوية 5000؛ الخزينة تعود 95000 والعودة إلى
        # OPEN صحيحة على مستوى النموذج.
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("5000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("95000"))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
        self.assertEqual(custody.remaining_balance, Decimal("5000"))
        # عكس ثانٍ مرفوض.
        resp2 = self.client.post(f"/api/custody/settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp2.status_code, 400, resp2.content)
