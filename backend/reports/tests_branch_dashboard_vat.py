"""اختبارات حزمة fixes8:
1. نطاق الفرع في الداش بورد — ميزان المراجعة وقائمة الدخل والأعمار
   والمبيعات والخزينة تتفق كلها على الفرع المختار، وعلى الشركة كلها
   عند اختيار «كل الفروع».
2. ملخص الداش بورد — API واحد يرجع أعدادًا وإجماليات فقط، وتطابق
   أرقامه الأرقام المحسوبة من البيانات نفسها.
3. تقسيم ضريبة المدخلات — القابلة للاسترداد فقط في الإقرار (140 لا
   190 في مثال 140 + 50)، والمرتجع بنفس التقسيم، ومطابقة 2100.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from rest_framework.test import APIClient

from accounting.services import get_account, trial_balance
from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return
from reports.services import (
    ar_aging,
    dashboard_summary,
    income_statement,
    sales_by_period,
    sales_by_product,
    sales_tax,
)
from reports.tests_tax import TaxReportBase
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from tax.services import (
    create_vat_return,
    seed_tax_codes,
    settle_vat_return,
    submit_vat_return,
    vat_by_code,
    vat_preview,
)
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class BranchDashboardTests(TaxReportBase):
    """فرع واحد مقابل كل الفروع: كل مؤشرات اللوحة على النطاق نفسه."""

    def setUp(self):
        super().setUp()
        # سنة اليوم أيضًا حتى تُرحَّل فواتير بتاريخ اليوم (ملخص اللوحة
        # يحسب إيراد اليوم/الشهر من تاريخ اليوم نفسه).
        create_fiscal_year(self.company, datetime.date.today().year)
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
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
        # self.approver يأتي من TaxReportBase.setUp (make_approver).
        self.today = datetime.date.today()
        self.cash_a = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.cash_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )

    def _sell(self, number, branch, qty):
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
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_one_branch_indicators_agree(self):
        self._sell("INV-A", self.branch, 10)  # 1000 في الفرع الرئيسي
        self._sell("INV-B", self.branch_b, 20)  # 2000 في الفرع الثاني
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash_a,
            kind="RECEIPT",
            amount=Decimal("500"),
            transaction_date=self.today,
        )

        tb_a = trial_balance(self.company, branch=self.branch)
        tb_b = trial_balance(self.company, branch=self.branch_b)
        tb_all = trial_balance(self.company)
        # مجموع الفرعين = الشركة كلها (كل القيود هنا بفرع).
        self.assertEqual(
            Decimal(tb_a["totals"]["debit"]) + Decimal(tb_b["totals"]["debit"]), Decimal(tb_all["totals"]["debit"])
        )
        self.assertEqual(
            Decimal(tb_a["totals"]["credit"]) + Decimal(tb_b["totals"]["credit"]), Decimal(tb_all["totals"]["credit"])
        )
        # ميزان الفرع متوازن.
        self.assertEqual(Decimal(tb_a["totals"]["debit"]), Decimal(tb_a["totals"]["credit"]))
        # رصيد النقدية 1000 في ميزان الفرع الرئيسي = قبض 500 فقط
        # (الفواتير آجلة بلا نقد).
        row_1000 = next(r for r in tb_a["rows"] if r["code"] == "1000")
        self.assertEqual(Decimal(row_1000["balance"]), Decimal("500.00"))

        # إيراد الفرع الرئيسي = 1000 مبيعات فقط: قبض الخزينة بلا مقابل
        # يُرحَّل على الحساب الوسيط 1990 ولا يُحتسب إيرادًا.
        self.assertEqual(
            Decimal(income_statement(self.company, self.today, self.today, branch=self.branch)["revenue"]),
            Decimal("1000.00"),
        )
        self.assertEqual(
            Decimal(income_statement(self.company, self.today, self.today, branch=self.branch_b)["revenue"]),
            Decimal("2000.00"),
        )
        self.assertEqual(Decimal(income_statement(self.company, self.today, self.today)["revenue"]), Decimal("3000.00"))

        self.assertEqual(Decimal(ar_aging(self.company, self.today, branch=self.branch)["total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today, branch=self.branch_b)["total"]), Decimal("2000.00"))
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("3000.00"))

        self.assertEqual(
            Decimal(sales_by_period(self.company, self.today, self.today, branch=self.branch)["total"]),
            Decimal("1000.00"),
        )
        self.assertEqual(
            Decimal(sales_by_product(self.company, self.today, self.today, branch=self.branch)["total_revenue"]),
            Decimal("1000.00"),
        )

    def test_trial_balance_api_honors_branch_header(self):
        self._sell("INV-A", self.branch, 10)
        self._sell("INV-B", self.branch_b, 20)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp_a = client.get(
            "/api/accounting/trial-balance/",
            {"company": self.company.pk},
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp_a.status_code, 200)
        tb_a = trial_balance(self.company, branch=self.branch)
        self.assertEqual(Decimal(resp_a.data["totals"]["debit"]), Decimal(tb_a["totals"]["debit"]))
        resp_all = client.get(
            "/api/accounting/trial-balance/",
            {"company": self.company.pk},
            HTTP_X_BRANCH="all",
        )
        self.assertEqual(resp_all.status_code, 200)
        tb_all = trial_balance(self.company)
        self.assertEqual(Decimal(resp_all.data["totals"]["debit"]), Decimal(tb_all["totals"]["debit"]))
        self.assertGreater(Decimal(resp_all.data["totals"]["debit"]), Decimal(resp_a.data["totals"]["debit"]))

    def test_dashboard_summary_matches_underlying_data(self):
        self._sell("INV-A", self.branch, 10)
        self._sell("INV-B", self.branch_b, 20)
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash_a,
            kind="RECEIPT",
            amount=Decimal("500"),
            transaction_date=self.today,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash_b,
            kind="RECEIPT",
            amount=Decimal("700"),
            transaction_date=self.today,
        )

        s_a = dashboard_summary(self.company, branch=self.branch)
        s_all = dashboard_summary(self.company)
        # خزينة الفرع = حساباته فقط؛ والكل = المجموع.
        self.assertEqual(Decimal(s_a["treasury_total"]), Decimal("500.00"))
        self.assertEqual(Decimal(s_all["treasury_total"]), Decimal("1200.00"))
        # ميزان الفرع في الملخص = ميزان المراجعة للفرع نفسه.
        tb_a = trial_balance(self.company, branch=self.branch)
        self.assertEqual(Decimal(s_a["trial_balance_totals"]["debit"]), Decimal(tb_a["totals"]["debit"]))
        self.assertEqual(Decimal(s_a["trial_balance_totals"]["credit"]), Decimal(tb_a["totals"]["credit"]))
        # إيراد اليوم/الشهر والأعمار والمبيعات للفرع نفسه — 1000 مبيعات
        # فقط: قبض الخزينة بلا مقابل على الحساب الوسيط 1990 لا إيراد.
        self.assertEqual(Decimal(s_a["today_revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(s_a["month_revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(s_a["ar_total"]), Decimal("1000.00"))
        # إيراد الكل = 3000 مبيعات فقط؛ القبضان على 1990 الوسيط.
        self.assertEqual(Decimal(s_all["today_revenue"]), Decimal("3000.00"))
        self.assertEqual(Decimal(s_all["ar_total"]), Decimal("3000.00"))
        # العدد: فواتير الفرع 1 والكل 2؛ المنتجات/العملاء على مستوى الشركة.
        self.assertEqual(s_a["counts"]["invoices"], 1)
        self.assertEqual(s_all["counts"]["invoices"], 2)
        self.assertEqual(s_a["counts"]["products"], 1)
        # الرسم الشهري: آخر شهر إيراده 1000 للفرع و3000 للكل.
        self.assertEqual(Decimal(s_a["chart"][-1]["revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(s_all["chart"][-1]["revenue"]), Decimal("3000.00"))
        # الأكثر مبيعًا: منتج واحد بإيراد الفرع.
        self.assertEqual(len(s_a["top_products"]), 1)
        self.assertEqual(Decimal(s_a["top_products"][0]["revenue"]), Decimal("1000.00"))
        # مبيعات اليوم للفرع.
        self.assertEqual(Decimal(s_a["today_retail_sales"]["total"]), Decimal("1000.00"))
        self.assertEqual(s_a["today_retail_sales"]["count"], 1)

    def test_dashboard_summary_endpoint(self):
        self._sell("INV-A", self.branch, 10)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(
            "/api/reports/dashboard-summary/",
            {"company": self.company.pk},
            HTTP_X_BRANCH=str(self.branch.pk),
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch_id"], self.branch.pk)
        self.assertEqual(Decimal(resp.data["today_revenue"]), Decimal("1000.00"))
        self.assertEqual(resp.data["counts"]["invoices"], 1)


class VatRecoverableSplitTests(TaxReportBase):
    """ضريبة مدخلات الإقرار = القابلة للاسترداد فقط (140 لا 190)."""

    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product_a = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.product_b = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product_a, quantity=Decimal("50"))
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product_b, quantity=Decimal("50"))
        self.day = datetime.date(2027, 1, 15)
        codes = {c.code: c for c in seed_tax_codes(self.company)}
        self.code_14 = codes["VAT-14"]
        self.code_sched = codes["VAT-5-SCHEDULE"]
        self.assertTrue(self.code_14.is_recoverable)
        self.assertFalse(self.code_sched.is_recoverable)

    def _buy_mixed(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-MIX",
            invoice_date=self.day,
        )
        self.line_14 = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product_a,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
            tax_code=self.code_14,
        )
        self.line_sched = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product_b,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.code_sched,
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _gl_2100(self):
        from accounting.services import effective_journal_lines

        agg = (
            effective_journal_lines(self.company)
            .filter(account__code="2100")
            .aggregate(
                d=Sum("debit"),
                c=Sum("credit"),
            )
        )
        return Decimal(agg["d"] or "0") - Decimal(agg["c"] or "0")

    def test_input_tax_is_recoverable_only(self):
        self._buy_mixed()  # بضاعة 2000 + ضريبة 190 (140 قابلة + 50 غير قابلة)
        result = sales_tax(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        inp = result["input"]
        self.assertEqual(Decimal(inp["purchase_tax"]), Decimal("190.00"))
        self.assertEqual(Decimal(inp["purchase_tax_recoverable"]), Decimal("140.00"))
        self.assertEqual(Decimal(inp["purchase_tax_non_recoverable"]), Decimal("50.00"))
        self.assertEqual(Decimal(inp["net_input_tax"]), Decimal("140.00"))
        self.assertEqual(result["monthly"][0]["input_tax"], "140.00")
        # الإقرار نفسه: مدخلات 140 لا 190.
        preview = vat_preview(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(preview["input_tax"]), Decimal("140.00"))
        by_code = vat_by_code(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(by_code["input"]["net_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(by_code["input"]["non_recoverable_tax"]), Decimal("50.00"))
        # القيد نفسه: 2100 = 140 فقط (الـ50 على 1200 تكلفة).
        self.assertEqual(self._gl_2100(), Decimal("140.00"))

    def test_return_keeps_same_split(self):
        invoice = self._buy_mixed()
        pret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-1",
            return_date=datetime.date(2027, 1, 22),
            purchase_invoice=invoice,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pret,
            product=self.product_b,
            invoice_line=self.line_sched,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
        )
        post_purchase_return(pret, user=self.user)
        result = sales_tax(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        inp = result["input"]
        # المرتجع ردّ الـ50 غير القابلة كلها؛ القابلة 140 بلا مرتجع.
        self.assertEqual(Decimal(inp["net_input_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(inp["purchase_returns_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(inp["purchase_returns_tax_non_recoverable"]), Decimal("50.00"))
        self.assertEqual(Decimal(inp["purchase_tax_non_recoverable"]), Decimal("50.00"))
        preview = vat_preview(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(preview["input_tax"]), Decimal("140.00"))
        by_code = vat_by_code(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(by_code["input"]["net_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(by_code["input"]["non_recoverable_tax"]), Decimal("0.00"))
        self.assertEqual(self._gl_2100(), Decimal("140.00"))

    def test_vat_settlement_journal_carries_treasury_branch(self):
        # الإقرار لا يُقدَّم عن شهر لم ينتهِ، فهذا الاختبار وحده ينتقل
        # إلى الشهر السابق المكتمل (بقية الاختبارات على تواريخها).
        month_end = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        month_start = month_end.replace(day=1)
        create_fiscal_year(self.company, month_start.year)
        self.day = month_start.replace(day=15)
        self._buy_mixed()  # صافي الإقرار −140 (دائن مسترد)
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        vat = create_vat_return(self.company, month_start, month_end, user=self.user)
        submit_vat_return(vat, user=self.user)
        settle_vat_return(
            vat, treasury_account=cash, settlement_date=month_end, user=self.user, allow_credit_refund=True
        )
        vat.refresh_from_db()
        entry = vat.settlement_entry
        self.assertIsNotNone(entry)
        self.assertEqual(entry.branch_id, self.branch.pk)
        # قيد التسوية في ميزان الفرع نفسه: 1000 مدين 140 (الاسترداد).
        tb_branch = trial_balance(self.company, branch=self.branch)
        row_1000 = next(r for r in tb_branch["rows"] if r["code"] == "1000")
        self.assertEqual(Decimal(row_1000["balance"]), Decimal("140.00"))
