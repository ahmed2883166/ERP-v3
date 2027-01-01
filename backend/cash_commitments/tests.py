"""اختبارات الالتزامات النقدية المجدولة: الإنشاء (بلا قيد) والدفعات
الجزئية والعكس والتخطيط الشهري وتنبيهات الاستحقاق.

الالتزام جدول تخطيط نقدي على حساب مستحق قائم — إنشاؤه لا يرحّل قيدًا،
والدفعة وحدها ترحّل (مدين الحساب المستحق / دائن الخزينة).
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
from alerts.services import collect_alerts
from core.models import Currency, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from cash_commitments.models import CashCommitment


def make_company(username="admin"):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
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


class CashCommitmentTestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2025)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2025, 1, 1),
            description="تمويل الصندوق",
        )
        self.usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", name_en="US Dollar", symbol="$")

    def _create(
        self,
        amount="12000",
        currency=None,
        rate=None,
        due="2025-02-15",
        payable="2100",
        type="TAX",
        title="ضريبة مستحقة",
    ):
        body = {
            "type": type,
            "title": title,
            "amount": amount,
            "currency": (currency or self.company.currency).pk,
            "due_date": due,
            "payable_account": get_account(self.company, payable).pk,
        }
        if rate is not None:
            body["exchange_rate"] = rate
        resp = self.client.post("/api/cash_commitments/commitments/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _pay(self, commitment_id, amount, date="2025-02-10", rate=None):
        body = {"amount": amount, "treasury_account": self.cash.pk, "payment_date": date}
        if rate is not None:
            body["exchange_rate"] = rate
        return self.client.post(f"/api/cash_commitments/commitments/{commitment_id}/pay/", body, format="json")


class CashCommitmentCreateTests(CashCommitmentTestBase):
    def test_create_posts_no_journal(self):
        data = self._create()
        self.assertEqual(data["status"], "OPEN")
        self.assertEqual(Decimal(data["amount_base"]), Decimal("12000"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("12000"))
        # إنشاء الالتزام لا يرحّل قيدًا: الحساب المستحق والخزينة كما هما.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_create_foreign_currency_converts_to_base(self):
        data = self._create(
            amount="1000",
            currency=self.usd,
            rate="50",
            title="إيجار بالدولار",
            type="RENT",
            payable="2120",
            due="2025-03-01",
        )
        self.assertEqual(Decimal(data["exchange_rate"]), Decimal("50"))
        self.assertEqual(Decimal(data["amount_base"]), Decimal("50000"))

    def test_create_foreign_currency_without_rate_refused(self):
        body = {
            "type": "RENT",
            "title": "إيجار",
            "amount": "1000",
            "currency": self.usd.pk,
            "due_date": "2025-03-01",
            "payable_account": get_account(self.company, "2120").pk,
        }
        resp = self.client.post("/api/cash_commitments/commitments/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(CashCommitment.objects.count(), 0)

    def test_create_non_payable_account_refused(self):
        resp = self.client.post(
            "/api/cash_commitments/commitments/",
            {
                "type": "OTHER",
                "title": "x",
                "amount": "100",
                "currency": self.company.currency.pk,
                "due_date": "2025-03-01",
                "payable_account": get_account(self.company, "1000").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class CashCommitmentPayTests(CashCommitmentTestBase):
    def test_partial_payment_posts_journal(self):
        com = self._create()
        resp = self._pay(com["id"], "5000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["amount_base"]), Decimal("5000"))
        detail = self.client.get(f"/api/cash_commitments/commitments/{com['id']}/").data
        self.assertEqual(detail["status"], "PARTIALLY_PAID")
        self.assertEqual(Decimal(detail["remaining_amount"]), Decimal("7000"))
        # مدين 2100 / دائن 1000.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("5000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("95000"))

    def test_full_payment_closes_commitment(self):
        com = self._create()
        self._pay(com["id"], "5000")
        resp = self._pay(com["id"], "7000")
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/cash_commitments/commitments/{com['id']}/").data
        self.assertEqual(detail["status"], "PAID")
        self.assertEqual(Decimal(detail["remaining_amount"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("12000"))

    def test_overpayment_refused(self):
        com = self._create()
        resp = self._pay(com["id"], "12001")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))

    def test_pay_after_full_refused(self):
        com = self._create()
        self._pay(com["id"], "12000")
        resp = self._pay(com["id"], "1")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_foreign_payment_uses_payment_date_rate(self):
        com = self._create(amount="1000", currency=self.usd, rate="50", payable="2120", type="RENT", due="2025-03-01")
        resp = self._pay(com["id"], "400", rate="52")
        self.assertEqual(resp.status_code, 201, resp.content)
        # نقد 400 × 52 = 20800؛ المستحق مدين بقيمته الدفترية
        # 400 × 50 = 20000 وفرق العملة المحقق 800 خسارة 5710.
        self.assertEqual(Decimal(resp.data["amount_base"]), Decimal("20800"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("20000"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("800"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("79200"))
        detail = self.client.get(f"/api/cash_commitments/commitments/{com['id']}/").data
        self.assertEqual(Decimal(detail["remaining_amount"]), Decimal("600"))
        self.assertEqual(Decimal(detail["remaining_base"]), Decimal("30000"))

    def test_foreign_full_payment_rate_up_realized_loss(self):
        # التزام 1000$ مسجل @50 = 50000، سداد @52 = 52000 نقدًا:
        # مدين المستحق 50000، مدين خسائر فروق عملة 2000،
        # دائن الخزينة 52000.
        com = self._create(amount="1000", currency=self.usd, rate="50", payable="2120", type="RENT", due="2025-03-01")
        resp = self._pay(com["id"], "1000", rate="52")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("50000"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("2000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("48000"))

    def test_foreign_full_payment_rate_down_realized_gain(self):
        # سداد @48 = 48000: مدين المستحق 50000، دائن أرباح فروق
        # عملة 2000، دائن الخزينة 48000.
        com = self._create(amount="1000", currency=self.usd, rate="50", payable="2120", type="RENT", due="2025-03-01")
        resp = self._pay(com["id"], "1000", rate="48")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("50000"))
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("-2000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("52000"))

    def test_reverse_foreign_payment_reverses_fx_line(self):
        com = self._create(amount="1000", currency=self.usd, rate="50", payable="2120", type="RENT", due="2025-03-01")
        payment = self._pay(com["id"], "1000", rate="52").data
        resp = self.client.post(f"/api/cash_commitments/payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_reverse_payment_restores_status_and_cash(self):
        com = self._create()
        payment = self._pay(com["id"], "5000").data
        resp = self.client.post(f"/api/cash_commitments/payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        detail = self.client.get(f"/api/cash_commitments/commitments/{com['id']}/").data
        self.assertEqual(detail["status"], "OPEN")
        self.assertEqual(Decimal(detail["remaining_amount"]), Decimal("12000"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))
        # العكس الثاني مرفوض.
        resp2 = self.client.post(f"/api/cash_commitments/payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp2.status_code, 400, resp2.content)


class CashCommitmentPlanningTests(CashCommitmentTestBase):
    def test_monthly_planning(self):
        self._create(amount="12000", due="2025-02-15", payable="2100")
        self._create(amount="8000", due="2025-02-20", payable="2120", type="RENT", title="إيجار فبراير")
        self._create(amount="5000", due="2025-03-05", payable="2200", type="PAYROLL", title="مرتبات مارس")
        com = self.client.get("/api/cash_commitments/commitments/?company=%s&search=ضريبة" % self.company.pk).data[
            "results"
        ][0]
        self._pay(com["id"], "4000")
        resp = self.client.get("/api/cash_commitments/commitments/planning/?company=%s&year=2025" % self.company.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["year"], 2025)
        feb = resp.data["months"][1]
        self.assertEqual(Decimal(feb["due_base"]), Decimal("20000"))
        self.assertEqual(Decimal(feb["paid_base"]), Decimal("4000"))
        self.assertEqual(Decimal(feb["remaining_base"]), Decimal("16000"))
        self.assertEqual(feb["commitments_count"], 2)
        mar = resp.data["months"][2]
        self.assertEqual(Decimal(mar["due_base"]), Decimal("5000"))
        self.assertEqual(Decimal(mar["remaining_base"]), Decimal("5000"))
        self.assertEqual(Decimal(resp.data["totals"]["due_base"]), Decimal("25000"))
        self.assertEqual(Decimal(resp.data["totals"]["remaining_base"]), Decimal("21000"))
        # رصيد النقدية المتاح = 100000 − 4000 دفعة.
        self.assertEqual(Decimal(resp.data["cash_available"]), Decimal("96000"))

    def test_planning_overdue_before_year(self):
        self._create(amount="3000", due="2024-12-10", payable="2100", title="متأخر من 2024")
        resp = self.client.get("/api/cash_commitments/commitments/planning/?company=%s&year=2025" % self.company.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["overdue_before_year_base"]), Decimal("3000"))
        self.assertEqual(resp.data["overdue_count"], 1)


class CashCommitmentAlertTests(CashCommitmentTestBase):
    def test_overdue_and_due_soon_alerts(self):
        self._create(amount="3000", due="2025-01-10", payable="2100", title="متأخر")
        self._create(
            amount="4000",
            due="2025-01-15",
            payable="2120",
            type="RENT",
            title="قريب",
        )
        result = collect_alerts(self.company, today=datetime.date(2025, 1, 12))
        kinds = [a["kind"] for a in result["alerts"]]
        self.assertIn("cash_commitment_overdue", kinds)
        self.assertIn("cash_commitment_due_soon", kinds)
        overdue = [a for a in result["alerts"] if a["kind"] == "cash_commitment_overdue"][0]
        self.assertEqual(overdue["severity"], "danger")
        self.assertEqual(overdue["link"], "/cash_commitments")

    def test_paid_commitment_produces_no_alert(self):
        com = self._create(amount="3000", due="2025-01-10", payable="2100")
        self._pay(com["id"], "3000", date="2025-01-09")
        result = collect_alerts(self.company, today=datetime.date(2025, 1, 12))
        kinds = [a["kind"] for a in result["alerts"]]
        self.assertNotIn("cash_commitment_overdue", kinds)
        self.assertNotIn("cash_commitment_due_soon", kinds)

    def test_petty_cash_low_balance_alert(self):
        from hr.models import Employee
        from hr.services import (
            assign_default_components,
            seed_company_hr_defaults,
        )

        seed_company_hr_defaults(self.company)
        emp = Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف 1",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(emp)
        resp = self.client.post(
            "/api/petty_cash/funds/",
            {
                "name": "صندوق",
                "code": "PC-LOW",
                "custodian": emp.pk,
                "approved_amount": "10000",
                "initial_funding_amount": "10000",
                "funding_treasury_account": self.cash.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        fund_id = resp.data["id"]
        # مصروف يخفض الرصيد إلى 500 (< 10% من 10000).
        self.client.post(
            f"/api/petty_cash/funds/{fund_id}/expense/",
            {
                "expense_account": get_account(self.company, "6000").pk,
                "amount": "9500",
                "description": "x",
                "receipt_ref": "ر1",
            },
            format="json",
        )
        result = collect_alerts(self.company)
        low = [a for a in result["alerts"] if a["kind"] == "petty_cash_low"]
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["severity"], "warning")
        self.assertEqual(low[0]["link"], "/petty_cash")
