"""اختبارات صندوق النثريات: التمويل والمصروف (بما فيه رفض الصرف الزائد)
والتسوية والجرد والتسليم والإغلاق والعكس — مع تأكيد القيود حسابًا بحساب.

حساب الصندوق في الدليل هو 1020 «صندوق النثريات»، مستقل عن
الخزينة العامة (1000) وعن عهد الموظفين (1160).
كل الأرقام محسوبة يدويًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import (
    effective_journal_lines,
    get_account,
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

from petty_cash.models import PettyCashFund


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
        username=username, password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def gl_balance(company, code):
    """رصيد حساب (مدين − دائن) من القيود الفعّالة (مرحّلة + معكوسة)."""
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


class PettyCashTestBase(TestCase):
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
        self._fund_treasury("100000")
        self.emp = self._employee("E001")
        self.emp2 = self._employee("E002")

    def _fund_treasury(self, amount):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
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

    def _create_fund(self, approved="10000", funding="10000", code="PC-01", custodian=None, date="2026-01-05"):
        body = {
            "name": "صندوق المكتب",
            "code": code,
            "custodian": (custodian or self.emp).pk,
            "approved_amount": approved,
            "initial_funding_amount": funding,
            "funding_treasury_account": self.cash.pk,
            "funding_date": date,
        }
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _expense(self, fund_id, amount="1000", account="6000", date="2026-01-10", receipt=None):
        # مرجع إيصال فريد لكل مصروف: مرجع الإيصال لا يتكرر داخل الصندوق.
        self._receipt_seq = getattr(self, "_receipt_seq", 0) + 1
        body = {
            "expense_account": get_account(self.company, account).pk,
            "amount": amount,
            "description": "قرطاسية",
            "receipt_ref": receipt or f"إيصال {self._receipt_seq}",
            "expense_date": date,
        }
        return self.client.post(f"/api/petty_cash/funds/{fund_id}/expense/", body, format="json")

    def _settle(self, fund_id, amount=None, date="2026-01-20"):
        body = {"treasury_account": self.cash.pk, "settlement_date": date}
        if amount is not None:
            body["replenishment_amount"] = amount
        return self.client.post(f"/api/petty_cash/funds/{fund_id}/settle/", body, format="json")

    def _count(self, fund_id, counted, date="2026-01-25"):
        body = {"counted_amount": counted, "count_date": date}
        return self.client.post(f"/api/petty_cash/funds/{fund_id}/count/", body, format="json")


class PettyCashFundTests(PettyCashTestBase):
    def test_create_fund_posts_journal(self):
        data = self._create_fund()
        self.assertEqual(data["status"], "ACTIVE")
        self.assertEqual(Decimal(data["current_balance"]), Decimal("10000"))
        # مدين 1020 / دائن 1000.
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("90000"))
        # حساب 1020 أُنشئ تلقائيًا باسم «صندوق النثريات».
        account = get_account(self.company, "1020")
        self.assertEqual(account.name_ar, "صندوق النثريات")
        self.assertEqual(account.kind, "asset")

    def test_funding_above_approved_refused(self):
        body = {
            "name": "صندوق",
            "code": "PC-02",
            "custodian": self.emp.pk,
            "approved_amount": "5000",
            "initial_funding_amount": "6000",
            "funding_treasury_account": self.cash.pk,
        }
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PettyCashFund.objects.count(), 0)

    def test_funding_above_treasury_balance_warns_negative(self):
        body = {
            "name": "صندوق",
            "code": "PC-02",
            "custodian": self.emp.pk,
            "approved_amount": "500000",
            "initial_funding_amount": "500000",
            "funding_treasury_account": self.cash.pk,
        }
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")

    def test_duplicate_code_refused(self):
        self._create_fund(code="PC-01")
        body = {
            "name": "صندوق آخر",
            "code": "PC-01",
            "custodian": self.emp.pk,
            "approved_amount": "5000",
            "initial_funding_amount": "5000",
            "funding_treasury_account": self.cash.pk,
        }
        resp = self.client.post("/api/petty_cash/funds/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class PettyCashExpenseTests(PettyCashTestBase):
    def test_expense_posts_journal_and_reduces_balance(self):
        fund = self._create_fund()
        resp = self._expense(fund["id"], amount="2500")
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("7500"))
        # مدين 6000 / دائن 1020.
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("2500"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("7500"))

    def test_overspend_refused(self):
        fund = self._create_fund(funding="1000")
        resp = self._expense(fund["id"], amount="1001")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("1000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))

    def test_expense_exact_balance_allowed(self):
        fund = self._create_fund(funding="1000")
        resp = self._expense(fund["id"], amount="1000")
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("0"))

    def test_expense_requires_expense_account(self):
        fund = self._create_fund()
        resp = self._expense(fund["id"], amount="100", account="1000")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_expense_restores_balance(self):
        fund = self._create_fund()
        expense = self._expense(fund["id"], amount="2000").data
        resp = self.client.post(f"/api/petty_cash/expenses/{expense['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        # العكس الثاني مرفوض.
        resp2 = self.client.post(f"/api/petty_cash/expenses/{expense['id']}/reverse/", {}, format="json")
        self.assertEqual(resp2.status_code, 400, resp2.content)


class PettyCashSettlementTests(PettyCashTestBase):
    def test_settle_replenishes_to_approved_by_default(self):
        fund = self._create_fund(approved="10000", funding="10000")
        self._expense(fund["id"], amount="4000")
        resp = self._settle(fund["id"])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["replenishment_amount"]), Decimal("4000"))
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("10000"))
        # الخزينة نقصت بالتمويل الأولي + إعادة التعبئة.
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("86000"))

    def test_settle_partial_amount(self):
        fund = self._create_fund(approved="10000", funding="10000")
        self._expense(fund["id"], amount="4000")
        resp = self._settle(fund["id"], amount="1500")
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("7500"))

    def test_settle_above_needed_refused(self):
        fund = self._create_fund(approved="10000", funding="10000")
        self._expense(fund["id"], amount="1000")
        resp = self._settle(fund["id"], amount="1001")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_settle_full_fund_refused(self):
        fund = self._create_fund()
        resp = self._settle(fund["id"])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_settlement_restores_state(self):
        fund = self._create_fund(approved="10000", funding="10000")
        self._expense(fund["id"], amount="3000")
        settlement = self._settle(fund["id"]).data
        resp = self.client.post(f"/api/petty_cash/settlements/{settlement['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("7000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("7000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("90000"))


class PettyCashCountTests(PettyCashTestBase):
    def test_count_exact_no_journal(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="2000")
        resp = self._count(fund["id"], "8000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("0"))
        self.assertIsNone(resp.data["adjustment_journal"])

    def test_count_shortage_posts_journal(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="2000")
        resp = self._count(fund["id"], "7500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("-500"))
        self.assertIsNotNone(resp.data["adjustment_journal"])
        # مدين 5790 فروقات جرد النقدية / دائن 1020؛ الرصيد أصبح المعدود.
        # (كان 5200 فروقات جرد المخزون — عجز نقدي لا علاقة له بالمخزون.)
        self.assertEqual(gl_balance(self.company, "5790"), Decimal("500"))
        self.assertEqual(gl_balance(self.company, "5200"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("7500"))
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("7500"))

    def test_count_surplus_posts_journal(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="2000")
        resp = self._count(fund["id"], "8500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("500"))
        # الزيادة تُقيَّد دائن 5790 فروقات جرد النقدية (لا 4200 إيرادات
        # أخرى)؛ وتمويل الصندوق من الخزينة قبض بلا مقابل → «قبض غير مصنّف»
        # 2190 التزامًا (M-015، ولم يعد 1990)، فـ4200 يبقى صفرًا.
        self.assertEqual(gl_balance(self.company, "5790"), Decimal("-500"))
        self.assertEqual(gl_balance(self.company, "2190"), Decimal("-100000"))
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("8500"))
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("8500"))


class PettyCashHandoverTests(PettyCashTestBase):
    def test_handover_moves_custody(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="1000")
        body = {"to_employee": self.emp2.pk, "counted_amount": "9000", "handover_date": "2026-01-28", "notes": "تسليم"}
        resp = self.client.post(f"/api/petty_cash/funds/{fund['id']}/handover/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["from_employee"], self.emp.pk)
        self.assertEqual(resp.data["to_employee"], self.emp2.pk)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("0"))
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(detail["custodian"], self.emp2.pk)
        # الرصيد لم يتغير (التسليم لا يرحّل قيدًا).
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("9000"))

    def test_handover_to_same_custodian_refused(self):
        fund = self._create_fund()
        body = {"to_employee": self.emp.pk, "counted_amount": "10000"}
        resp = self.client.post(f"/api/petty_cash/funds/{fund['id']}/handover/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_handover_posts_the_shortage_to_cash_differences(self):
        """عجز التسليم يُرحَّل فورًا (تقرير ١٧ ديسمبر، بند ٢/١١).

        كان الفرق يُسجَّل على التسليم وحده بلا قيد، فيُغلق الصندوق ويُردّ
        للخزينة أكثر من النقد الموجود والعجز يختفي. الآن: 5790 مدين 500 /
        1020 دائن 500، ورصيد الصندوق 9,500 كما عُدّ.
        """
        fund = self._create_fund()
        body = {"to_employee": self.emp2.pk, "counted_amount": "9500"}
        resp = self.client.post(f"/api/petty_cash/funds/{fund['id']}/handover/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("-500"))
        self.assertEqual(gl_balance(self.company, "5790"), Decimal("500"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("9500"))
        from petty_cash.models import PettyCashFund

        self.assertEqual(PettyCashFund.objects.get(pk=fund["id"]).current_balance, Decimal("9500"))


class PettyCashCloseTests(PettyCashTestBase):
    def test_close_returns_remaining_to_treasury(self):
        fund = self._create_fund()
        self._expense(fund["id"], amount="3000")
        body = {"treasury_account": self.cash.pk}
        resp = self.client.post(f"/api/petty_cash/funds/{fund['id']}/close/", body, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CLOSED")
        self.assertEqual(Decimal(resp.data["current_balance"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("0"))
        # الخزينة: 100000 تمويل − 10000 تمويل الصندوق + 7000 مردود = 97000.
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("97000"))

    def test_expense_on_closed_fund_refused(self):
        fund = self._create_fund()
        self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/close/", {"treasury_account": self.cash.pk}, format="json"
        )
        resp = self._expense(fund["id"], amount="100")
        self.assertEqual(resp.status_code, 400, resp.content)


class PettyCashSearchTests(PettyCashTestBase):
    def test_search_by_name(self):
        self._create_fund(code="PC-01")
        self._create_fund(code="PC-02", custodian=self.emp2)
        resp = self.client.get("/api/petty_cash/funds/?company=%s&search=PC-02" % self.company.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["code"], "PC-02")
