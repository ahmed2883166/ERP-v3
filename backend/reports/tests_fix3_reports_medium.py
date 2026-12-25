"""دفعة 3 — بنود متوسطة تقارير فرعية وشاشات (78617e94).

كل اختبار يثبت سيناريو البند بأرقامه: مجمل بعد تكاليف مباشرة، تقسيم
ميزانية 1900، هامش صافي سالب، ربحية فاتورة، مقدمات دفترية، راكد،
لوحة بقطع تاريخي، دوران ومشتريات آجلة، لقطة تأمينات، صافي ضريبة
بعد مرحّل، وفترة معكوسة في تقارير الأنشطة.
"""

import datetime
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.tests import make_company
from reports.services import (
    _insurance_config,
    ap_aging,
    ar_aging,
    balance_sheet,
    dashboard_summary,
    financial_ratios,
    income_statement,
    sales_by_customer,
    sales_by_invoice,
    sales_tax,
    stock_report,
)
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, Stock, StockMovement

D = Decimal
JAN1 = datetime.date(2026, 1, 1)
JAN31 = datetime.date(2026, 1, 31)


def _journal(company, branch, day, lines, description="اختبار دفعة 3"):
    return post_journal(
        company=company,
        branch=branch,
        entry_date=day,
        description=description,
        lines=[{"account": code, "debit": D(debit), "credit": D(credit)} for code, debit, credit in lines],
    )


class Fix3MediumReportsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)

    def test_gross_profit_after_direct_activity_costs(self):
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 10),
            [("1100", "100000", "0"), ("4300", "0", "100000")],
        )
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 11),
            [("6300", "70000", "0"), ("5300", "10000", "0"), ("2000", "0", "80000")],
        )
        report = income_statement(self.company, JAN1, JAN31)
        self.assertEqual(report["gross_profit_before_direct_activity_costs"], "100000.00")
        self.assertEqual(report["direct_activity_costs"], "80000.00")
        self.assertEqual(report["gross_profit"], "20000.00")
        self.assertEqual(report["net_income"], "20000.00")

    def test_balance_sheet_split_and_sections_reclassify_clearing(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع مستقبل")
        from accounting.services import get_or_create_account

        get_or_create_account(self.company, "1900")
        ChartOfAccount.objects.filter(company=self.company, code="1200").update(statement_class="CURRENT_ASSET")
        _journal(
            self.company,
            branch2,
            datetime.date(2026, 1, 10),
            [("5000", "200", "0"), ("1900", "0", "200")],
        )
        sheet = balance_sheet(self.company, JAN31, branch=branch2)
        self.assertEqual(sheet["assets"], "0.00")
        self.assertEqual(sheet["liabilities"], "200.00")
        self.assertEqual(sheet["statement_split"]["current_assets"], "0.00")
        self.assertEqual(sheet["statement_split"]["current_liabilities"], "200.00")
        sections = {section["key"]: section for section in sheet["sections"]}
        self.assertEqual(sections["current_liabilities"]["total"], "200.00")
        if "current_assets" in sections:
            self.assertNotEqual(sections["current_assets"]["total"], "-200.00")

    def test_negative_net_margin_is_blank_and_invoice_profitability(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company, name="صنف", sku="F3-1", purchase_price=D("60"), sale_price=D("100")
        )
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SR-F3",
            return_date=datetime.date(2026, 1, 15),
            status=SalesReturn.Status.POSTED,
            subtotal=D("20000"),
            tax_total=D("0"),
            total=D("20000"),
        )
        row = sales_by_customer(self.company, JAN1, JAN31)["rows"][0]
        self.assertEqual(row["net_sales"], "-20000.00")
        self.assertIsNone(row["gross_margin_pct"])

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-F3",
            invoice_date=datetime.date(2026, 1, 20),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("10000"),
            tax_total=D("1400"),
            total=D("11400"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=D("100"),
            unit_price=D("100"),
            tax_rate=D("14"),
            cogs_amount=D("6000"),
        )
        inv_row = sales_by_invoice(self.company, JAN1, JAN31)["rows"][0]
        self.assertEqual(inv_row["gross_profit"], "4000.00")
        self.assertEqual(inv_row["gross_margin_pct"], "40.00")

    def test_ledger_advance_balances_in_aging(self):
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 10),
            [("1000", "40000", "0"), ("2140", "0", "40000")],
        )
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 11),
            [("1190", "30000", "0"), ("1000", "0", "30000")],
        )
        self.assertEqual(ar_aging(self.company, JAN31)["ledger_advance_balance_2140"], "40000.00")
        self.assertEqual(ap_aging(self.company, JAN31)["ledger_advance_balance_1190"], "30000.00")

    def test_slow_moving_stock_flag(self):
        product = Product.objects.create(
            company=self.company, name="راكد", sku="F3-SLOW", purchase_price=D("10"), sale_price=D("20")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=D("5"))
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            kind=StockMovement.Kind.OPENING,
            quantity=D("5"),
            unit_cost=D("10"),
            movement_date=datetime.date(2025, 1, 1),
        )
        report = stock_report(self.company, as_of=JAN31)
        row = [r for r in report["rows"] if r["product_id"] == product.pk][0]
        self.assertTrue(row["slow_moving"])
        self.assertEqual(row["last_movement_date"], "2025-01-01")
        self.assertGreaterEqual(report["slow_moving_count"], 1)

    def test_dashboard_as_of_excludes_future_journal(self):
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 2, 1),
            [("1100", "20000", "0"), ("4000", "0", "20000")],
        )
        dash = dashboard_summary(self.company, branch=self.branch, as_of=JAN31)
        self.assertEqual(dash["as_of"], "2026-01-31")
        self.assertEqual(dash["month_revenue"], "0.00")
        self.assertEqual(dash["trial_balance_totals"]["debit"], "0.00")
        self.assertIn("ar_net_total", dash)

    def test_turnover_ratios_and_credit_purchases(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورد", opening_balance=0)
        create_fiscal_year(self.company, 2025)
        _journal(
            self.company,
            self.branch,
            datetime.date(2025, 12, 31),
            [("1200", "50000", "0"), ("1100", "50000", "0"), ("2000", "0", "40000"), ("3100", "0", "60000")],
        )
        _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 15),
            [("1100", "100000", "0"), ("4000", "0", "100000"), ("5000", "60000", "0"), ("1200", "0", "60000")],
        )
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-F3",
            invoice_date=datetime.date(2026, 1, 20),
            status=PurchaseInvoice.Status.POSTED,
            subtotal=D("80000"),
            tax_total=D("0"),
            total=D("80000"),
        )
        ratios = financial_ratios(self.company, JAN1, JAN31, 2025)
        by_key = {row["key"]: row for row in ratios["ratios"]}
        for key in ("inventory_turnover", "receivables_turnover", "payables_turnover"):
            self.assertIn(key, by_key)
            self.assertIsNotNone(by_key[key]["value"], key)
        self.assertEqual(ratios["components"]["credit_purchases"], "80000.00")

    def test_insurance_config_reads_cycle_snapshot(self):
        cycle = SimpleNamespace(
            company=self.company,
            period_end=JAN31,
            rule_set_id=1,
            rule_set=SimpleNamespace(
                configuration={
                    "insurance": {
                        "min_base": "1000",
                        "max_base": "99999",
                        "employee_rate": "0.11",
                        "employer_rate": "0.1875",
                    }
                }
            ),
            rule_configuration_snapshot={
                "insurance": {
                    "min_base": "1000",
                    "max_base": "12600",
                    "employee_rate": "0.11",
                    "employer_rate": "0.1875",
                },
                "_snapshot": {"rule_set": 1},
            },
        )
        employee = SimpleNamespace(is_saudi_national=True)
        cfg = _insurance_config(cycle, employee)
        self.assertEqual(cfg["max_base"], D("12600"))

    def test_sales_tax_net_after_carryforward(self):
        # مرحّل مدين 5,000 على 2100 (ضريبة مدخلات زائدة من قبل الفترة).
        create_fiscal_year(self.company, 2025)
        _journal(
            self.company,
            self.branch,
            datetime.date(2025, 12, 31),
            [("2100", "5000", "0"), ("3100", "0", "5000")],
        )
        customer = create_customer_with_opening(company=self.company, name="عميل ضريبة", opening_balance=0)
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-TAX-F3",
            invoice_date=datetime.date(2026, 1, 10),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("10000"),
            tax_total=D("1400"),
            total=D("11400"),
        )
        report = sales_tax(self.company, JAN1, JAN31)
        self.assertEqual(report["opening_carryforward"], "-5000.00")
        self.assertEqual(report["period_net"], "1400.00")
        self.assertEqual(report["net_payable"], "-3600.00")
        self.assertTrue(report["net_is_credit"])

    def test_activity_reports_reject_reversed_period(self):
        from cartrade.services import vehicle_profitability
        from logistics.services import waybill_profit_report
        from restaurant.reports import restaurant_activity_report
        from services.services import service_reports

        for fn, kwargs in (
            (waybill_profit_report, {"date_from": JAN31, "date_to": JAN1}),
            (restaurant_activity_report, {"date_from": JAN31, "date_to": JAN1}),
            (vehicle_profitability, {"date_from": JAN31, "date_to": JAN1}),
        ):
            with self.assertRaises(ValidationError):
                fn(self.company, **kwargs)
        with self.assertRaises(ValidationError):
            service_reports(company=self.company, date_from=JAN31, date_to=JAN1)

    def test_supplier_advance_reversed_later_shows_in_its_month(self):
        from accounting.services import get_account, reverse_journal
        from purchasing.models import SupplierAdvance
        from reports.services import partner_statement
        from treasury.models import TreasuryAccount, TreasuryTransaction

        supplier = create_supplier_with_opening(company=self.company, name="مورد مقدمة", opening_balance=0)
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=D("100000"),
            current_balance=D("100000"),
        )
        entry = _journal(
            self.company,
            self.branch,
            datetime.date(2026, 1, 10),
            [("1190", "50000", "0"), ("1010", "0", "50000")],
        )
        txn = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=bank,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=D("50000"),
            transaction_date=datetime.date(2026, 1, 10),
            counterpart_account=get_account(self.company, "1190"),
            journal_entry=entry,
        )
        SupplierAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            treasury_account=bank,
            treasury_transaction=txn,
            number="SA-F3",
            advance_date=datetime.date(2026, 1, 10),
            amount=D("50000"),
            status=SupplierAdvance.Status.REVERSED,
        )
        reverse_journal(entry, created_by=self.user, entry_date=datetime.date(2026, 2, 5))
        january = partner_statement(self.company, "supplier", supplier, JAN1, JAN31)
        self.assertEqual(january["advance_closing_balance"], "50000.00")
        february = partner_statement(
            self.company, "supplier", supplier, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)
        )
        self.assertEqual(february["advance_opening_balance"], "50000.00")
        self.assertEqual(february["advance_closing_balance"], "0.00")

    def test_vehicle_profit_allocates_document_discount_and_ignores_draft(self):
        from cartrade.models import Vehicle
        from cartrade.services import vehicle_profitability

        customer = create_customer_with_opening(company=self.company, name="عميل سيارة", opening_balance=0)
        product = Product.objects.create(company=self.company, name="سيارة", sku="F3-CAR")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-CAR-F3",
            invoice_date=datetime.date(2026, 1, 20),
            status=SalesInvoice.Status.POSTED,
            subtotal=D("100000"),
            discount_total=D("10000"),
            tax_total=D("0"),
            total=D("90000"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=D("1"), unit_price=D("100000"), tax_rate=D("0")
        )
        Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            chassis_number="F3-CH1",
            make="Mercedes",
            status=Vehicle.Status.SOLD,
            sale_invoice_line=line,
        )
        draft = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-CAR-DRAFT",
            invoice_date=datetime.date(2026, 1, 21),
            status=SalesInvoice.Status.DRAFT,
            subtotal=D("100000"),
            total=D("100000"),
        )
        draft_line = SalesInvoiceLine.objects.create(
            invoice=draft, product=product, quantity=D("1"), unit_price=D("100000"), tax_rate=D("0")
        )
        Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            chassis_number="F3-CH2",
            make="Mercedes",
            status=Vehicle.Status.SOLD,
            sale_invoice_line=draft_line,
        )
        rows = {row["chassis_number"]: row for row in vehicle_profitability(self.company)}
        self.assertEqual(rows["F3-CH1"]["document_discount_share"], "10000.00")
        self.assertEqual(rows["F3-CH1"]["sale_price"], "90000.00")
        self.assertEqual(rows["F3-CH2"]["sale_price"], "0.00")
        self.assertEqual(rows["F3-CH2"]["profit"], "0.00")

    def test_reorder_suggestion_one_row_per_product_branch(self):
        product = Product.objects.create(
            company=self.company,
            name="حد طلب",
            sku="F3-REORDER",
            purchase_price=D("10"),
            sale_price=D("20"),
            reorder_level=D("10"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=D("3"))
        report = stock_report(self.company, as_of=JAN31)
        suggestions = [r for r in report["reorder_suggestions"] if r["product_id"] == product.pk]
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(Decimal(suggestions[0]["suggested_order_quantity"]), Decimal("7"))
