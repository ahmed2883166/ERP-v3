"""اختبارات التقارير: قائمة الدخل والميزانية توازنان، وأعمار الذمم FIFO."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, trial_balance
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import (
    ar_aging,
    balance_sheet,
    financial_ratios,
    income_statement,
    income_statement_comparison,
    sales_by_customer,
    sales_by_period,
    sales_by_product,
    stock_report,
)
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount


class ReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
        )
        self.today = datetime.date.today()
        self.first = self.today.replace(day=1)

    def _sell(self, qty="4", date=None):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{qty}-{date or self.today}",
            invoice_date=date or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_income_statement_balances(self):
        self._sell(qty="4")  # إيراد 400، تكلفة 200
        result = income_statement(self.company, self.first, self.today)
        self.assertEqual(Decimal(result["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["cogs"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["gross_profit"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("200.00"))

    def test_balance_sheet_balances(self):
        # استلام 20 @ 50 عبر فاتورة شراء أولًا حتى يكون المخزون في الدفاتر
        # (Dr مخزون 1000 / Cr مورّد 1000)، ثم بيع 4.
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
        from purchasing.services import post_purchase_invoice

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        Stock.objects.filter(branch=self.branch, product=self.product).delete()
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=supplier, number="PI-BS", invoice_date=self.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self._sell(qty="4")
        result = balance_sheet(self.company, self.today)
        # أصول: مخزون 800 + عملاء 400 = 1200
        # خصوم: مورّد 1000 — حقوق: صافي ربح 200 → 1200 = 1000 + 200
        self.assertTrue(result["balanced"], result)
        self.assertEqual(Decimal(result["difference"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["assets"]), Decimal("1200.00"))
        self.assertEqual(Decimal(result["liabilities"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("200.00"))

    def test_balance_sheet_endpoint(self):
        self._sell(qty="2")
        resp = self.client.get("/api/reports/balance-sheet/", {"company": self.company.pk, "as_of": str(self.today)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["balanced"])

    def test_ar_aging_fifo_allocation(self):
        old_date = self.today - datetime.timedelta(days=45)
        new_date = self.today - datetime.timedelta(days=5)
        self._sell(qty="2", date=old_date)  # 200 قبل 45 يومًا
        self._sell(qty="3", date=new_date)  # 300 قبل 5 أيام
        # تحصيل 250: يغطي القديمة (200) + 50 من الجديدة
        from retail.services import create_customer_receipt

        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("250"),
            created_by=self.user,
        )
        result = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(result["total"]), Decimal("250.00"))
        # بلا شرط سداد: المتبقي قبل 5 أيام متأخر 1–30 لا جارٍ.
        self.assertEqual(Decimal(result["buckets"]["1_30"]), Decimal("250.00"))
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["buckets"]["31_60"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["overdue"]), Decimal("250.00"))
        self.assertEqual(len(result["customers"]), 1)

    def test_ar_aging_opening_balance_consumed_by_receipt(self):
        """الرصيد الافتتاحي للعميل يستهلكه التحصيل أولًا: افتتاحي 5000
        وتحصيل 2000 → الأعمار 3000 في شريحة 90+ وتطابق 1100."""
        from accounting.services import effective_journal_lines

        cust = create_customer_with_opening(company=self.company, name="عميل افتتاحي", opening_balance=Decimal("5000"))
        from retail.services import create_customer_receipt

        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=cust,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("2000"),
            created_by=self.user,
        )
        result = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(result["total"]), Decimal("3000.00"))
        # L-034: الافتتاحي يُصنَّف بتاريخ سريانه الفعلي لا في +90 دائمًا.
        # قيد الافتتاح اليوم ⇒ العمر صفر ⇒ شريحة جارية، وغير متأخر.
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("3000.00"))
        self.assertEqual(Decimal(result["buckets"]["over_90"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["overdue"]), Decimal("0.00"))
        row = [c for c in result["customers"] if c["customer_id"] == cust.pk][0]
        self.assertEqual(Decimal(row["overdue"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["total"]), Decimal("3000.00"))
        gl_1100 = sum(
            (row.debit - row.credit for row in effective_journal_lines(self.company).filter(account__code="1100")),
            Decimal("0"),
        )
        self.assertEqual(gl_1100, Decimal("3000"))
        # تحصيل باقي الافتتاحي يصفّر الأعمار.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=cust,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("3000"),
            created_by=self.user,
        )
        result = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(result["total"]), Decimal("0.00"))

    def test_ar_aging_opening_balance_aged_by_its_effective_date(self):
        """L-034: افتتاحي ساريًا من ٢٠٠ يوم يقع في +90، لا شريحة جارية."""
        from accounting.models import JournalEntry

        cust = create_customer_with_opening(
            company=self.company, name="عميل افتتاحي قديم", opening_balance=Decimal("5000")
        )
        old_date = self.today - datetime.timedelta(days=200)
        JournalEntry.objects.filter(source_type="customer_opening", source_id=str(cust.pk)).update(entry_date=old_date)

        result = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(result["buckets"]["over_90"]), Decimal("5000.00"))
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["overdue"]), Decimal("5000.00"))

    def test_sales_by_product(self):
        self._sell(qty="4")
        result = sales_by_product(self.company, self.first, self.today)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(Decimal(row["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(row["cogs"]), Decimal("200.00"))
        self.assertEqual(Decimal(row["gross_profit"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["total_revenue"]), Decimal("400.00"))

    def test_sales_by_customer_and_period(self):
        self._sell(qty="4")
        by_customer = sales_by_customer(self.company, self.first, self.today)
        self.assertEqual(len(by_customer["rows"]), 1)
        self.assertEqual(Decimal(by_customer["rows"][0]["net_sales"]), Decimal("400.00"))
        by_period = sales_by_period(self.company, self.first, self.today, group="month")
        self.assertEqual(len(by_period["rows"]), 1)
        self.assertEqual(Decimal(by_period["rows"][0]["total"]), Decimal("400.00"))
        by_day = sales_by_period(self.company, self.first, self.today, group="day")
        self.assertEqual(len(by_day["rows"]), 1)

    def test_stock_report_valuation(self):
        result = stock_report(self.company)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(Decimal(row["quantity"]), Decimal("20"))
        # 20 × 50 (FIFO — لا طبقات، fallback سعر الشراء)
        self.assertEqual(Decimal(row["value"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["total_value"]), Decimal("1000.00"))
        self.assertFalse(row["low_stock"])

    def test_reports_endpoints(self):
        self._sell(qty="2")
        for path in (
            "income-statement",
            "ar-aging",
            "sales-by-product",
            "sales-by-customer",
            "sales-by-period",
            "stock",
        ):
            resp = self.client.get(
                f"/api/reports/{path}/",
                {
                    "company": self.company.pk,
                    "date_from": str(self.first),
                    "date_to": str(self.today),
                    "as_of": str(self.today),
                },
            )
            self.assertEqual(resp.status_code, 200, (path, resp.content))


class BalanceSheetCompletenessTests(TestCase):
    """ميزانية متوازنة بعد الإقفال ومع الحسابات المنشأة عند الحاجة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()

    def _journal(self, debit_code, credit_code, amount, entry_date=None):
        from accounting.services import get_or_create_account, post_journal

        return post_journal(
            company=self.company,
            entry_date=entry_date or self.today,
            description="قيد اختبار ميزانية",
            lines=[
                {"account": get_or_create_account(self.company, debit_code), "debit": amount, "credit": 0},
                {"account": get_or_create_account(self.company, credit_code), "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_balance_sheet_balances_after_closing_and_lazy_accounts(self):
        from accounting.closing import close_fiscal_year
        from core.services import create_fiscal_year

        fy = create_fiscal_year(self.company, 2024)
        d = datetime.date(2024, 6, 15)
        self._journal("1000", "4000", 1000, d)  # إيراد
        self._journal("6000", "1000", 300, d)  # مصروف نقدي
        self._journal("6000", "2120", 200, d)  # مصروف مستحق
        self._journal("1200", "2020", 500, d)  # بضاعة مستلمة لم تُفوتر
        self._journal("6000", "2320", 150, d)  # تأمين محتجَز
        self._journal("1000", "4710", 80, d)  # ربح فروق عملة
        self._journal("5710", "1000", 30, d)  # خسارة فروق عملة
        # قائمة الدخل تشمل فروق العملة: إيراد 1080، مصروفات أخرى 680.
        income = income_statement(self.company, datetime.date(2024, 1, 1), datetime.date(2024, 12, 31))
        self.assertEqual(Decimal(income["revenue"]), Decimal("1080.00"))
        self.assertEqual(Decimal(income["other_expenses"]), Decimal("680.00"))
        self.assertEqual(Decimal(income["net_income"]), Decimal("400.00"))
        close_fiscal_year(self.company, fy, user=self.user)
        result = balance_sheet(self.company, datetime.date(2024, 12, 31))
        self.assertTrue(result["balanced"], result)
        self.assertEqual(Decimal(result["difference"]), Decimal("0.00"))
        # خصوم: 2120 (200) + 2020 (500) + 2320 (150) = 850
        self.assertEqual(Decimal(result["liabilities"]), Decimal("850.00"))
        # حقوق ملكية: أرباح مرحلة 3200 = صافي ربح 400 بعد الإقفال
        self.assertEqual(Decimal(result["equity"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("0.00"))

    def test_every_seeded_or_lazy_account_is_classified_exactly_once(self):
        from accounting.models import ChartOfAccount
        from accounting.services import DEFAULT_CHART, _KNOWN_ACCOUNTS
        from reports.services import (
            ALL_EXPENSE_CODES,
            ASSET_CODES,
            CURRENT_ASSET_CODES,
            EQUITY_CODES,
            LIABILITY_CODES,
            REVENUE_CODES,
        )

        expected = {kind: set() for kind in ChartOfAccount.Kind.values}
        for code, _name, kind in DEFAULT_CHART:
            expected[str(kind)].add(code)
        for code, (_name, kind) in _KNOWN_ACCOUNTS.items():
            expected[str(kind)].add(code)
        self.assertEqual(ASSET_CODES, expected["asset"])
        self.assertEqual(LIABILITY_CODES, expected["liability"])
        self.assertEqual(EQUITY_CODES, expected["equity"])
        self.assertEqual(REVENUE_CODES, expected["revenue"])
        self.assertEqual(ALL_EXPENSE_CODES, expected["expense"])
        classified = [ASSET_CODES, LIABILITY_CODES, EQUITY_CODES, REVENUE_CODES, ALL_EXPENSE_CODES]
        self.assertEqual(sum(len(codes) for codes in classified), len(set().union(*classified)))
        self.assertTrue(CURRENT_ASSET_CODES <= ASSET_CODES)
        self.assertEqual(ASSET_CODES - CURRENT_ASSET_CODES, {"1400", "1410"})

    def test_custom_revenue_and_expense_accounts_enter_income_statement(self):
        from accounting.models import ChartOfAccount
        from accounting.services import post_journal

        revenue = ChartOfAccount.objects.create(
            company=self.company, code="4999", name_ar="إيراد مخصص", kind=ChartOfAccount.Kind.REVENUE
        )
        expense = ChartOfAccount.objects.create(
            company=self.company, code="6999", name_ar="مصروف مخصص", kind=ChartOfAccount.Kind.EXPENSE
        )
        cash = get_account(self.company, "1000")
        for debit, credit, amount in ((cash, revenue, 700), (expense, cash, 200)):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="حساب مخصص",
                lines=[
                    {"account": debit, "debit": amount, "credit": 0},
                    {"account": credit, "debit": 0, "credit": amount},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        result = income_statement(self.company, self.today, self.today)
        self.assertEqual(Decimal(result["revenue"]), Decimal("700.00"))
        self.assertEqual(Decimal(result["other_expenses"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("500.00"))


class IncomeStatementAfterClosingTests(TestCase):
    """قائمة الدخل بعد الإقفال: الإقفال يصفّر الإيرادات/المصروفات في
    الأستاذ العام (3200) لكن قائمة الدخل للسنة نفسها تبقى برقم
    النشاط الحقيقي — قيود الإقفال مستبعدة منها لا من الميزانية."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)
        self.start = datetime.date(2024, 1, 1)
        self.end = datetime.date(2024, 12, 31)
        self.june = datetime.date(2024, 6, 15)

    def _pl(self, revenue="250000", expense="50000"):
        from accounting.services import post_journal

        if revenue:
            post_journal(
                company=self.company,
                entry_date=self.june,
                description="إيراد اختبار",
                lines=[
                    {"account": "1000", "debit": Decimal(revenue)},
                    {"account": "4000", "credit": Decimal(revenue)},
                ],
            )
        if expense:
            post_journal(
                company=self.company,
                entry_date=self.june,
                description="مصروف اختبار",
                lines=[
                    {"account": "6000", "debit": Decimal(expense)},
                    {"account": "1000", "credit": Decimal(expense)},
                ],
            )

    def test_income_statement_before_and_after_closing(self):
        from accounting.closing import close_fiscal_year

        self._pl()
        before = income_statement(self.company, self.start, self.end)
        self.assertEqual(Decimal(before["revenue"]), Decimal("250000.00"))
        self.assertEqual(Decimal(before["net_income"]), Decimal("200000.00"))
        close_fiscal_year(self.company, self.fy24, user=self.user)
        after = income_statement(self.company, self.start, self.end)
        self.assertEqual(Decimal(after["revenue"]), Decimal("250000.00"))
        self.assertEqual(Decimal(after["other_expenses"]), Decimal("50000.00"))
        self.assertEqual(Decimal(after["net_income"]), Decimal("200000.00"))
        # ميزان المراجعة يحتفظ بالإقفال: الإيراد/المصروف صفر، و3200
        # دائنة بصافي الربح.
        tb = {
            r["code"]: Decimal(r["balance"])
            for r in trial_balance(self.company, date_from=self.start, date_to=self.end)["rows"]
        }
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("6000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("3200"), Decimal("-200000"))
        # الميزانية تحتفظ بالإقفال: متوازنة، حقوق الملكية = الربح،
        # وصافي ربح الفترة فيها صفر (رحّل إلى 3200).
        bs = balance_sheet(self.company, self.end)
        self.assertTrue(bs["balanced"], bs)
        self.assertEqual(Decimal(bs["equity"]), Decimal("200000.00"))
        self.assertEqual(Decimal(bs["net_income"]), Decimal("0.00"))

    def test_income_statement_comparison_and_ratios_after_closing(self):
        from accounting.closing import close_fiscal_year

        self._pl()
        close_fiscal_year(self.company, self.fy24, user=self.user)
        comp = income_statement_comparison(self.company, self.start, self.end, 2023)
        self.assertEqual(Decimal(comp["current"]["revenue"]), Decimal("250000.00"))
        self.assertEqual(Decimal(comp["current"]["net_income"]), Decimal("200000.00"))
        self.assertEqual(Decimal(comp["prior"]["net_income"]), Decimal("0.00"))
        ratios = financial_ratios(self.company, self.start, self.end, 2023)
        by_key = {r["key"]: r["value"] for r in ratios["ratios"]}
        self.assertEqual(by_key["net_margin"], "0.8000")
        self.assertEqual(by_key["gross_margin"], "1.0000")
        self.assertEqual(Decimal(ratios["components"]["net_income"]), Decimal("200000.00"))
