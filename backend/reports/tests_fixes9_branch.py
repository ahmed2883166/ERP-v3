"""اختبارات fixes9 — نطاق الفرع متسق في كل التقارير.

1. عدّاد فواتير اللوحة = المرحّلة فقط (لا مسودة ولا معكوسة).
3. القيد الافتتاحي العام يقبل فرعًا اختياريًا؛ بلا فرع يظهر في
   «كل الفروع» فقط.
4. مطابقة اللوحة مع افتتاحي بلا فرع وقيود قديمة بلا فرع وفرعين.
6/8. التدفقات النقدية بأقسامها وبنطاق الفرع.
7. دفتر الأستاذ العام بنطاق الفرع يطابق ميزان مراجعة الفرع.
"""

import datetime
from decimal import Decimal

from accounting.opening import post_opening_entry
from accounting.services import get_account, post_journal, trial_balance
from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from reports.services import cash_flow, dashboard_summary, general_ledger
from reports.tests_tax import TaxReportBase
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    reverse_sales_invoice,
    submit_sales_invoice,
)


def tb_balance(company, code, branch=None):
    rows = {r["code"]: Decimal(r["balance"]) for r in trial_balance(company, branch=branch)["rows"]}
    return rows.get(code, Decimal("0"))


class Fixes9BranchTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        create_fiscal_year(self.company, datetime.date.today().year)
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        for branch in (self.branch, self.branch_b):
            Stock.objects.create(company=self.company, branch=branch, product=self.product, quantity=Decimal("50"))

    def _invoice(self, number, branch, qty, post=True):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        if post:
            submit_sales_invoice(invoice, user=self.user)
            approve_sales_invoice(invoice, user=self.approver)
            post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _cash_journal(self, amount, counterpart_code, branch, debit_cash=True):
        cash = get_account(self.company, "1000")
        counterpart = get_account(self.company, counterpart_code)
        amount = Decimal(amount)
        lines = [
            {
                "account": cash,
                "debit": amount if debit_cash else Decimal("0"),
                "credit": Decimal("0") if debit_cash else amount,
            },
            {
                "account": counterpart,
                "debit": Decimal("0") if debit_cash else amount,
                "credit": amount if debit_cash else Decimal("0"),
            },
        ]
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="حركة نقدية اختبار",
            lines=lines,
            created_by=self.user,
            branch=branch,
            confirm_negative_treasury=True,
        )

    # -- 1: عدّاد الفواتير -------------------------------------------------
    def test_dashboard_invoice_counter_posted_only(self):
        self._invoice("INV-POSTED", self.branch, 1)
        self._invoice("INV-DRAFT", self.branch, 1, post=False)
        reversed_inv = self._invoice("INV-REV", self.branch, 1)
        reverse_sales_invoice(reversed_inv, created_by=self.user)
        self._invoice("INV-B", self.branch_b, 1)

        summary_a = dashboard_summary(self.company, branch=self.branch)
        summary_all = dashboard_summary(self.company)
        self.assertEqual(summary_a["counts"]["invoices"], 1)
        self.assertEqual(summary_all["counts"]["invoices"], 2)

    # -- 12: إجمالي الخزينة النشطة فقط ------------------------------------
    def test_dashboard_treasury_total_active_only(self):
        from treasury.models import TreasuryAccount

        TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق نشط",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000"),
            is_active=True,
        )
        TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق معطَّل",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("7777"),
            is_active=False,
        )
        summary = dashboard_summary(self.company, branch=self.branch)
        self.assertEqual(Decimal(summary["treasury_total"]), Decimal("1000"))

    # -- 3: القيد الافتتاحي والفرع -----------------------------------------
    def test_opening_entry_branchless_company_level_only(self):
        entry = post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ],
            self.today,
            user=self.user,
        )
        self.assertIsNone(entry.branch_id)
        self.assertEqual(tb_balance(self.company, "1200", self.branch), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "1200"), Decimal("5000"))

    def test_opening_entry_with_branch_appears_in_branch_tb(self):
        entry = post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ],
            self.today,
            user=self.user,
            branch=self.branch,
        )
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual(tb_balance(self.company, "1200", self.branch), Decimal("5000"))
        self.assertEqual(tb_balance(self.company, "1200", self.branch_b), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "1200"), Decimal("5000"))

    def test_opening_entry_api_branch(self):
        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {
                "entry_date": str(self.today),
                "branch": self.branch.pk,
                "lines": [
                    {"account": "1200", "debit": "700", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "700"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(tb_balance(self.company, "1200", self.branch), Decimal("700"))
        status_resp = self.client.get("/api/accounting/opening-entry/")
        self.assertEqual(status_resp.data["branch_id"], self.branch.pk)

    # -- 4: مطابقة اللوحة مع بلا فرع ---------------------------------------
    def test_dashboard_reconciles_with_branchless_opening_and_old_entries(self):
        # افتتاحي بلا فرع 5000 مخزون، وقيد قديم بلا فرع نقدية 300.
        post_opening_entry(
            self.company,
            [
                {"account": "1200", "debit": "5000", "credit": "0"},
                {"account": "3100", "debit": "0", "credit": "5000"},
            ],
            self.today,
            user=self.user,
        )
        self._cash_journal("300", "4200", None)
        # فواتير جديدة بفرعين: أ = 1000، ب = 2000.
        self._invoice("INV-A", self.branch, 10)
        self._invoice("INV-B", self.branch_b, 20)

        tb_a = trial_balance(self.company, branch=self.branch)
        tb_b = trial_balance(self.company, branch=self.branch_b)
        tb_all = trial_balance(self.company)
        # مجموع الفرعين + بلا فرع (5000 افتتاحي + 300 نقدية، مدينًا
        # ودائنًا) = الشركة كلها.
        branchless = Decimal("5300")
        self.assertEqual(
            Decimal(tb_a["totals"]["debit"]) + Decimal(tb_b["totals"]["debit"]) + branchless,
            Decimal(tb_all["totals"]["debit"]),
        )
        self.assertEqual(
            Decimal(tb_a["totals"]["credit"]) + Decimal(tb_b["totals"]["credit"]) + branchless,
            Decimal(tb_all["totals"]["credit"]),
        )
        # مؤشرات اللوحة على النطاق نفسه: إيراد الشهر أ=1000، ب=2000،
        # الكل=3300 (شاملًا 300 بلا فرع).
        self.assertEqual(Decimal(dashboard_summary(self.company, branch=self.branch)["month_revenue"]), Decimal("1000"))
        self.assertEqual(
            Decimal(dashboard_summary(self.company, branch=self.branch_b)["month_revenue"]), Decimal("2000")
        )
        # 4200 (300 بلا فرع) إيراد آخر لا نشاط: المؤشر 3000، والـ300 بند منفصل
        # (كان 3300 قبل فصل إيراد النشاط عن الإيراد الآخر — ٣٠/١٢).
        self.assertEqual(Decimal(dashboard_summary(self.company)["month_revenue"]), Decimal("3000"))
        self.assertEqual(Decimal(dashboard_summary(self.company)["month_other_revenue"]), Decimal("300"))
        # أعمار العملاء: أ=1000، ب=2000، الكل=3000.
        self.assertEqual(Decimal(dashboard_summary(self.company, branch=self.branch)["ar_total"]), Decimal("1000"))
        self.assertEqual(Decimal(dashboard_summary(self.company)["ar_total"]), Decimal("3000"))

    # -- 6/8: التدفقات النقدية ---------------------------------------------
    def test_cash_flow_sections_and_branch_scope(self):
        # تشغيلية: قبض 1000 مقابل إيراد في أ؛ استثمارية: شراء أصل
        # 400 نقدًا في أ؛ تمويلية: رأس مال 2000 في ب؛ بلا فرع: 300.
        self._cash_journal("1000", "4200", self.branch)
        self._cash_journal("400", "1400", self.branch, debit_cash=False)
        self._cash_journal("2000", "3000", self.branch_b)
        self._cash_journal("300", "4200", None)

        cf_a = cash_flow(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(cf_a["operating"]["net"]), Decimal("1000"))
        self.assertEqual(Decimal(cf_a["investing"]["net"]), Decimal("-400"))
        self.assertEqual(Decimal(cf_a["financing"]["net"]), Decimal("0"))
        self.assertEqual(Decimal(cf_a["net_cash_flow"]), Decimal("600"))
        self.assertEqual(Decimal(cf_a["closing_cash"]), Decimal("600"))
        self.assertEqual(Decimal(cf_a["check_difference"]), Decimal("0"))

        cf_b = cash_flow(self.company, self.today, self.today, branch=self.branch_b)
        self.assertEqual(Decimal(cf_b["financing"]["net"]), Decimal("2000"))
        self.assertEqual(Decimal(cf_b["operating"]["net"]), Decimal("0"))
        self.assertEqual(Decimal(cf_b["closing_cash"]), Decimal("2000"))

        cf_all = cash_flow(self.company, self.today, self.today)
        # الكل = أ + ب + بلا فرع (300 تشغيلية).
        self.assertEqual(Decimal(cf_all["operating"]["net"]), Decimal("1300"))
        self.assertEqual(Decimal(cf_all["investing"]["net"]), Decimal("-400"))
        self.assertEqual(Decimal(cf_all["financing"]["net"]), Decimal("2000"))
        self.assertEqual(Decimal(cf_all["net_cash_flow"]), Decimal("2900"))
        self.assertEqual(Decimal(cf_all["closing_cash"]), Decimal("2900"))
        self.assertEqual(Decimal(cf_all["check_difference"]), Decimal("0"))

    def test_cash_flow_api_branch_header(self):
        self._cash_journal("1000", "4200", self.branch)
        self._cash_journal("2000", "3000", self.branch_b)
        resp = self.client.get(
            f"/api/reports/cash-flow/?company={self.company.pk}&date_from={self.today}&date_to={self.today}",
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["operating"]["net"]), Decimal("1000"))
        self.assertEqual(Decimal(resp.data["financing"]["net"]), Decimal("0"))

    # -- 7: دفتر الأستاذ العام ---------------------------------------------
    def test_general_ledger_branch_matches_branch_trial_balance(self):
        # حركات 1100: أ مدين 1000، ب مدين 2000، بلا فرع مدين 500.
        for amount, branch in (("1000", self.branch), ("2000", self.branch_b), ("500", None)):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="حركة عملاء",
                lines=[
                    {"account": get_account(self.company, "1100"), "debit": Decimal(amount), "credit": Decimal("0")},
                    {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal(amount)},
                ],
                created_by=self.user,
                branch=branch,
            )
        account = get_account(self.company, "1100")
        gl_a = general_ledger(self.company, account, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(gl_a["closing_balance"]), Decimal("1000"))
        self.assertEqual(Decimal(gl_a["closing_balance"]), tb_balance(self.company, "1100", self.branch))
        self.assertEqual(len(gl_a["lines"]), 1)

        gl_all = general_ledger(self.company, account, self.today, self.today)
        self.assertEqual(Decimal(gl_all["closing_balance"]), Decimal("3500"))
        self.assertEqual(Decimal(gl_all["closing_balance"]), tb_balance(self.company, "1100"))

    def test_general_ledger_api_branch_header(self):
        self._cash_journal("1000", "4200", self.branch)
        self._cash_journal("2000", "4200", self.branch_b)
        resp = self.client.get(
            f"/api/reports/general-ledger/?company={self.company.pk}&account=1000&date_from={self.today}&date_to={self.today}",
            HTTP_X_BRANCH=str(self.branch_b.pk),
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["closing_balance"]), Decimal("2000"))
