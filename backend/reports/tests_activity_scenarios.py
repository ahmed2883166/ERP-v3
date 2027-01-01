"""سيناريوهات محاسبية كاملة لكل نشاط: افتتاح ← عمليات ← إقفال.

كل اختبار شركة مستقلة في سنة 2027، بأرقام محسوبة يدويًا. الهدف ليس
إعادة اختبار كل شاشة، بل إثبات أن دورة النشاط كلها تنتهي بقيود
متوازنة، وميزان مراجعة متوازن، وقائمة دخل وميزانية صحيحتين قبل
الإقفال وبعده، وأن الأرصدة الفرعية (عملاء/موردون/مخزون/خزينة)
تطابق دفتر الأستاذ.
"""

import datetime
from decimal import Decimal
from types import SimpleNamespace

from django.db.models import Sum
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year, pre_close_check, reopen_fiscal_year
from accounting.models import JournalEntry
from accounting.services import (
    accounting_settings,
    effective_journal_lines,
    get_account,
    post_journal,
    seed_default_chart,
    trial_balance,
)
from assets.models import Asset, AssetCategory
from assets.services import seed_asset_categories
from contracting.models import Project
from contracting.services import project_cost_report
from core.test_support import drop_older_fiscal_years
from core.models import FiscalYear, User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee, PayrollRuleSet
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice
from purchasing.services import supplier_outstanding
from reports.services import balance_sheet, income_statement
from retail.costing import stock_value
from retail.models import Product, Stock
from retail.services import customer_outstanding
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction
from warehouses.models import Warehouse

# السنة نسبية: السنة الماضية. كانت مثبتة على 2027 فصار كل تاريخ في
# السيناريو مستقبليًا بعد إضافة حارس «تاريخ الدفع لا يكون في المستقبل»،
# والسيناريو يسجّل دفعات — فتبقى السنة الماضية صالحة مع مرور الوقت.
YEAR = timezone.localdate().year - 1
JAN_1 = datetime.date(YEAR, 1, 1)
DEC_31 = datetime.date(YEAR, 12, 31)
NEXT_JAN_1 = datetime.date(YEAR + 1, 1, 1)


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


class ActivityScenarioBase(TestCase):
    """إعداد شركة مستقلة برأس مال افتتاحي نقدي وقيد افتتاح حقيقي."""

    def make_company(self, *, activities=(), opening="100000", name="شركة سيناريو"):
        company = create_company_with_setup(name=name)
        # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
        from core.test_support import open_rollover_periods

        open_rollover_periods(company)
        seed_default_chart(company)
        # ربط حسابات استحقاق إيراد النقل والتكلفة (إعدادات المحاسبة) —
        # سيناريو النقل يسلم بوالص، والتسليم يرفض بلا ربط. إعداد فقط.
        settings_row = accounting_settings(company)
        settings_row.unbilled_revenue_account = get_account(company, "4010")
        settings_row.unbilled_receivable_account = get_account(company, "1230")
        settings_row.transport_cost_account = get_account(company, "6100")
        settings_row.owner_payable_account = get_account(company, "2000")
        settings_row.accrued_expense_account = get_account(company, "2120")
        # مخصص الإجازات: حسابان مربوطان (البرنامج لا يُنشئهما). هنا على
        # حسابي المستحقات والمرتبات الافتراضيين — التست عن منطق المخصص.
        settings_row.leave_provision_account = get_account(company, "2120")
        settings_row.leave_provision_expense_account = get_account(company, "6200")
        settings_row.save()
        activate_core_modules(company)
        for activity in activities:
            activate_activity(company, activity)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        admin = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=company,
            branch=branch,
        )
        assign_role(admin, roles["admin"], company, branch)
        accountant = User.objects.create_user(
            username="accountant",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=company,
            branch=branch,
        )
        assign_role(accountant, roles["accountant"], company, branch)
        create_fiscal_year(company, YEAR)
        create_fiscal_year(company, YEAR + 1)
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
            opening_balance=Decimal(opening),
            current_balance=Decimal(opening),
        )
        # قيد الافتتاح: رأس المال نقدًا. رصيد الخزينة الفرعي مضبوط على
        # القيمة نفسها حتى يمكن مطابقته مع حساب 1000 طوال السيناريو.
        post_journal(
            company=company,
            entry_date=JAN_1,
            description="قيد افتتاحي — رأس المال نقدًا",
            lines=[
                {"account": "1000", "debit": Decimal(opening), "credit": Decimal("0")},
                {"account": "3000", "debit": Decimal("0"), "credit": Decimal(opening)},
            ],
            source_type="scenario_opening",
            created_by=admin,
        )
        client = APIClient()
        client.force_authenticate(user=admin)
        return SimpleNamespace(
            company=company,
            branch=branch,
            admin=admin,
            accountant=accountant,
            roles=roles,
            client=client,
            cash=cash,
            opening=Decimal(opening),
        )

    # ------------------------------------------------------------ أدوات API
    def post_ok(self, ctx, url, payload=None, status=200):
        resp = ctx.client.post(url, payload or {}, format="json")
        self.assertEqual(resp.status_code, status, resp.content)
        return resp.data

    def post_sales_invoice(self, ctx, invoice_id):
        self.post_ok(ctx, f"/api/retail/invoices/{invoice_id}/submit/")
        ctx.client.force_authenticate(user=ctx.accountant)
        self.post_ok(ctx, f"/api/retail/invoices/{invoice_id}/approve/")
        ctx.client.force_authenticate(user=ctx.admin)
        return self.post_ok(ctx, f"/api/retail/invoices/{invoice_id}/post/")

    def purchase_product(self, ctx, supplier, product, *, quantity, unit_cost, date, tax_rate="0"):
        invoice = self.post_ok(
            ctx,
            "/api/purchasing/invoices/",
            {
                "branch": ctx.branch.pk,
                "supplier": supplier.pk,
                "invoice_date": str(date),
                "lines": [
                    {
                        "product": product.pk,
                        "quantity": str(quantity),
                        "unit_cost": str(unit_cost),
                        "tax_rate": str(tax_rate),
                    }
                ],
            },
            status=201,
        )
        self.post_ok(ctx, f"/api/purchasing/invoices/{invoice['id']}/post/")
        return PurchaseInvoice.objects.get(pk=invoice["id"])

    def supplier_payment(self, ctx, supplier, amount, date):
        return self.post_ok(
            ctx,
            "/api/purchasing/payments/",
            {
                "branch": ctx.branch.pk,
                "supplier": supplier.pk,
                "treasury_account": ctx.cash.pk,
                "payment_date": str(date),
                "amount": str(amount),
            },
            status=201,
        )

    def customer_receipt(self, ctx, customer, amount, date):
        return self.post_ok(
            ctx,
            "/api/retail/customer-receipts/",
            {
                "branch": ctx.branch.pk,
                "customer": customer.pk,
                "treasury_account": ctx.cash.pk,
                "receipt_date": str(date),
                "amount": str(amount),
            },
            status=201,
        )

    # ------------------------------------------------------- مطابقات دفترية
    def gl(self, company, code, as_of=None):
        lines = effective_journal_lines(company).filter(account__code=code)
        if as_of is not None:
            lines = lines.filter(entry__entry_date__lte=as_of)
        totals = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0")))

    def assert_money(self, actual, expected):
        self.assertEqual(money(actual), money(expected))

    def assert_journals_balanced(self, company):
        entries = (
            JournalEntry.objects.filter(company=company)
            .annotate(debit_total=Sum("lines__debit"), credit_total=Sum("lines__credit"))
            .order_by("id")
        )
        self.assertGreater(entries.count(), 1)
        for entry in entries:
            self.assertEqual(
                money(entry.debit_total or 0),
                money(entry.credit_total or 0),
                f"قيد غير متوازن: {entry.number} {entry.description}",
            )

    def assert_trial_balance(self, company, as_of=DEC_31):
        tb = trial_balance(company, date_to=as_of)
        self.assertEqual(money(tb["totals"]["debit"]), money(tb["totals"]["credit"]))
        return {row["code"]: row for row in tb["rows"]}

    def assert_cash_matches_gl(self, ctx, expected):
        ctx.cash.refresh_from_db()
        self.assert_money(ctx.cash.current_balance, expected)
        self.assert_money(self.gl(ctx.company, "1000"), expected)

    def assert_statements_before_close(
        self,
        ctx,
        *,
        revenue,
        cogs="0",
        project_costs="0",
        other_expenses="0",
        net,
        assets,
        liabilities="0",
    ):
        self.assert_journals_balanced(ctx.company)
        self.assert_trial_balance(ctx.company)
        statement = income_statement(ctx.company, JAN_1, DEC_31)
        self.assert_money(statement["revenue"], revenue)
        self.assert_money(statement["cogs"], cogs)
        self.assert_money(statement["project_costs"], project_costs)
        self.assert_money(statement["other_expenses"], other_expenses)
        self.assert_money(statement["net_income"], net)

        sheet = balance_sheet(ctx.company, DEC_31)
        self.assertTrue(sheet["balanced"], sheet)
        self.assert_money(sheet["assets"], assets)
        self.assert_money(sheet["liabilities"], liabilities)
        self.assert_money(sheet["equity"], ctx.opening)
        self.assert_money(sheet["net_income"], net)
        self.assert_money(sheet["total_equity"], ctx.opening + Decimal(str(net)))

    def close_and_assert_carry(
        self,
        ctx,
        *,
        net,
        assets,
        liabilities="0",
        revenue="0",
        cogs="0",
        project_costs="0",
        other_expenses="0",
        confirm_no_payroll_months=None,
    ):
        fiscal_year = FiscalYear.objects.get(company=ctx.company, name=str(YEAR))
        self.assertEqual(
            pre_close_check(ctx.company, fiscal_year, confirmed_no_payroll_months=confirm_no_payroll_months), []
        )
        drop_older_fiscal_years(ctx.company, fiscal_year)
        closed_year, closing_entry = close_fiscal_year(
            ctx.company, fiscal_year, user=ctx.admin, confirm_no_payroll_months=confirm_no_payroll_months
        )
        self.assertTrue(closed_year.is_closed)
        self.assertIsNotNone(closing_entry)

        self.assert_journals_balanced(ctx.company)
        rows = self.assert_trial_balance(ctx.company)
        for row in rows.values():
            if row["kind"] in ("revenue", "expense"):
                self.assert_money(row["balance"], "0")
        self.assert_money(self.gl(ctx.company, "3200"), -Decimal(str(net)))

        # قائمة الدخل بعد الإقفال تعرض أداء السنة الحقيقي كما قبل
        # الإقفال (قيود الإقفال مستثناة منها)؛ ميزان القيد والميزانية
        # وحدهما يصفّران الإيراد والمصروف وصافي السنة.
        statement = income_statement(ctx.company, JAN_1, DEC_31)
        self.assert_money(statement["revenue"], revenue)
        self.assert_money(statement["cogs"], cogs)
        self.assert_money(statement["project_costs"], project_costs)
        self.assert_money(statement["other_expenses"], other_expenses)
        self.assert_money(statement["net_income"], net)

        expected_total_equity = ctx.opening + Decimal(str(net))
        for as_of in (DEC_31, NEXT_JAN_1):
            sheet = balance_sheet(ctx.company, as_of)
            self.assertTrue(sheet["balanced"], sheet)
            self.assert_money(sheet["assets"], assets)
            self.assert_money(sheet["liabilities"], liabilities)
            self.assert_money(sheet["equity"], expected_total_equity)
            self.assert_money(sheet["net_income"], "0")
            self.assert_money(sheet["total_equity"], expected_total_equity)

        with self.assertRaises(ValueError):
            post_journal(
                company=ctx.company,
                entry_date=datetime.date(YEAR, 6, 15),
                description="ترحيل داخل سنة مقفلة",
                lines=[
                    {"account": "6000", "debit": Decimal("1"), "credit": Decimal("0")},
                    {"account": "1000", "debit": Decimal("0"), "credit": Decimal("1")},
                ],
                created_by=ctx.admin,
            )


class RetailTradeScenarioTests(ActivityScenarioBase):
    def test_purchase_sale_returns_receipt_payment_stock_and_closing(self):
        ctx = self.make_company(activities=("retail",), opening="100000")
        customer = create_customer_with_opening(company=ctx.company, name="عميل تجارة", opening_balance=0)
        supplier = create_supplier_with_opening(company=ctx.company, name="مورد تجارة", opening_balance=0)
        product = Product.objects.create(
            company=ctx.company,
            name="صنف تجارة",
            sku="SCN-RETAIL",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
            cost_method="FIFO",
        )

        # شراء 20×50 + ضريبة 14% = 1140؛ بيع 10×100 + ضريبة = 1140.
        purchase = self.purchase_product(
            ctx,
            supplier,
            product,
            quantity="20",
            unit_cost="50",
            date=datetime.date(YEAR, 1, 5),
            tax_rate="14",
        )
        sale = self.post_ok(
            ctx,
            "/api/retail/invoices/",
            {
                "branch": ctx.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": f"{YEAR}-01-10",
                "lines": [
                    {
                        "product": product.pk,
                        "quantity": "10",
                        "unit_price": "100",
                        "tax_rate": "14",
                    }
                ],
            },
            status=201,
        )
        self.post_sales_invoice(ctx, sale["id"])
        from retail.models import SalesInvoice

        sale_obj = SalesInvoice.objects.get(pk=sale["id"])

        # مرتجع بيع وحدتين (228) ومرتجع شراء 3 وحدات (171).
        sales_return = self.post_ok(
            ctx,
            "/api/retail/returns/",
            {
                "branch": ctx.branch.pk,
                "customer": customer.pk,
                "sales_invoice": sale_obj.pk,
                "return_date": f"{YEAR}-01-12",
                "lines": [
                    {
                        "product": product.pk,
                        "invoice_line": sale_obj.lines.first().pk,
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "14",
                    }
                ],
            },
            status=201,
        )
        self.post_ok(ctx, f"/api/retail/returns/{sales_return['id']}/post/")
        purchase_return = self.post_ok(
            ctx,
            "/api/purchasing/returns/",
            {
                "branch": ctx.branch.pk,
                "supplier": supplier.pk,
                "purchase_invoice": purchase.pk,
                "return_date": f"{YEAR}-01-15",
                "lines": [
                    {
                        "product": product.pk,
                        "invoice_line": purchase.lines.first().pk,
                        "quantity": "3",
                        "unit_cost": "50",
                        "tax_rate": "14",
                    }
                ],
            },
            status=201,
        )
        self.post_ok(ctx, f"/api/purchasing/returns/{purchase_return['id']}/post/")

        self.customer_receipt(ctx, customer, "912", datetime.date(YEAR, 1, 20))
        self.supplier_payment(ctx, supplier, "969", datetime.date(YEAR, 1, 21))

        stock = Stock.objects.get(company=ctx.company, branch=ctx.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("9.000"))
        self.assert_money(stock_value(ctx.company, ctx.branch, product), "450")
        self.assert_money(customer_outstanding(ctx.company, customer), "0")
        self.assert_money(supplier_outstanding(ctx.company, supplier), "0")
        self.assert_money(self.gl(ctx.company, "1100"), "0")
        self.assert_money(self.gl(ctx.company, "2000"), "0")
        self.assert_money(self.gl(ctx.company, "1200"), "450")
        # ضريبة مدخلات 140 − مخرجات صافية 112 − مرتجع شراء 21 = 7 مدينة.
        self.assert_money(self.gl(ctx.company, "2100"), "7")
        self.assert_cash_matches_gl(ctx, "99943")

        self.assert_statements_before_close(
            ctx,
            revenue="800",
            cogs="400",
            net="400",
            assets="100393",
            liabilities="-7",
        )
        self.close_and_assert_carry(ctx, net="400", assets="100393", liabilities="-7", revenue="800", cogs="400")


class ContractingScenarioTests(ActivityScenarioBase):
    def test_progress_billing_cost_retention_collection_and_closing(self):
        ctx = self.make_company(activities=("contracting", "retail"), opening="200000")
        customer = create_customer_with_opening(company=ctx.company, name="مالك المشروع", opening_balance=0)
        project = self.post_ok(
            ctx,
            "/api/contracting/projects/",
            {"name": "برج سيناريو", "client": customer.pk, "budget": "100000", "status": "ACTIVE"},
            status=201,
        )
        contract = self.post_ok(
            ctx,
            "/api/contracting/contracts/",
            {
                "project": project["id"],
                "title": "عقد البرج",
                "amount": "100000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            status=201,
        )
        boq = self.post_ok(
            ctx,
            "/api/contracting/boq-items/",
            {
                "project": project["id"],
                "code": "B1",
                "description": "خرسانة",
                "unit": "م3",
                "quantity": "100",
                "unit_price": "1000",
            },
            status=201,
        )
        billing = self.post_ok(
            ctx,
            "/api/contracting/billings/",
            {
                "project": project["id"],
                "contract": contract["id"],
                "billing_date": f"{YEAR}-02-01",
                "retention_rate": "10",
                "lines": [{"boq_item": boq["id"], "executed_quantity": "40", "unit_price": "1000"}],
            },
            status=201,
        )
        ctx.client.force_authenticate(user=ctx.accountant)
        approved = self.post_ok(ctx, f"/api/contracting/billings/{billing['id']}/approve/")
        ctx.client.force_authenticate(user=ctx.admin)
        self.assert_money(approved["amount"], "40000")
        self.assert_money(approved["retention_amount"], "4000")
        self.assert_money(approved["net_amount"], "36000")

        self.post_ok(
            ctx,
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": ctx.branch.pk,
                "treasury_account": ctx.cash.pk,
                "collection_date": f"{YEAR}-02-05",
                "amount": "36000",
            },
            status=201,
        )
        self.post_ok(
            ctx,
            "/api/contracting/direct-expenses/",
            {
                "branch": ctx.branch.pk,
                "project": project["id"],
                "treasury_account": ctx.cash.pk,
                "description": "نقل وتشغيل معدات",
                "amount": "15000",
                "expense_date": f"{YEAR}-02-10",
            },
            status=201,
        )
        self.post_ok(
            ctx,
            f"/api/contracting/billings/{billing['id']}/release/",
            {"amount": "4000", "release_date": f"{YEAR}-02-15"},
            status=201,
        )
        self.post_ok(
            ctx,
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": ctx.branch.pk,
                "treasury_account": ctx.cash.pk,
                "collection_date": f"{YEAR}-02-16",
                "amount": "4000",
            },
            status=201,
        )

        report = project_cost_report(Project.objects.get(pk=project["id"]))
        self.assert_money(report["revenue"], "40000")
        self.assert_money(report["total_cost"], "15000")
        self.assert_money(report["gross_profit"], "25000")
        self.assert_money(self.gl(ctx.company, "1100"), "0")
        self.assert_money(self.gl(ctx.company, "1310"), "0")
        self.assert_money(self.gl(ctx.company, "4300"), "-40000")
        self.assert_money(self.gl(ctx.company, "6300"), "15000")
        self.assert_cash_matches_gl(ctx, "225000")

        self.assert_statements_before_close(
            ctx,
            revenue="40000",
            project_costs="15000",
            net="25000",
            assets="225000",
        )
        self.close_and_assert_carry(ctx, net="25000", assets="225000", revenue="40000", project_costs="15000")


class AssetsScenarioTests(ActivityScenarioBase):
    def test_acquisition_depreciation_disposal_and_closing(self):
        ctx = self.make_company(opening="200000")
        seed_asset_categories(ctx.company)
        category = AssetCategory.objects.get(company=ctx.company, code="equipment")
        asset_data = self.post_ok(
            ctx,
            f"/api/assets/assets/?company={ctx.company.id}",
            {
                "branch": ctx.branch.pk,
                "category": category.pk,
                # الاسم مولّد من الشجرة (١٩ ديسمبر) فصار للقراءة فقط.
                "acquisition_date": f"{YEAR}-01-01",
                "original_cost": "120000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            status=201,
        )
        self.post_ok(
            ctx,
            f"/api/assets/assets/{asset_data['id']}/acquire_cash/?company={ctx.company.id}",
            {"treasury_account": ctx.cash.pk},
        )
        for month in (1, 2):
            result = self.post_ok(
                ctx,
                f"/api/assets/depreciation-runs/?company={ctx.company.id}",
                {"year": YEAR, "month": month},
            )
            self.assert_money(result["total_amount"], "10000")

        asset = Asset.objects.get(pk=asset_data["id"])
        self.assert_money(asset.original_cost, "120000")
        self.assert_money(asset.accumulated_depreciation, "20000")
        self.assert_money(asset.net_book_value, "100000")
        self.assert_money(self.gl(ctx.company, "1400"), "120000")
        self.assert_money(self.gl(ctx.company, "1410"), "-20000")

        disposal = self.post_ok(
            ctx,
            f"/api/assets/assets/{asset_data['id']}/dispose/?company={ctx.company.id}",
            {
                "disposal_date": f"{YEAR}-03-05",
                "proceeds": "115000",
                "treasury_account": ctx.cash.pk,
            },
        )
        # إهلاك جزئي مارس 1612.90؛ المجمع 21612.90؛ الربح 16612.90.
        self.assert_money(disposal["accumulated_depreciation"], "21612.90")
        self.assert_money(disposal["gain"], "16612.90")
        asset.refresh_from_db()
        self.assertEqual(asset.status, "DISPOSED")
        self.assert_money(self.gl(ctx.company, "1400"), "0")
        self.assert_money(self.gl(ctx.company, "1410"), "0")
        self.assert_money(self.gl(ctx.company, "6400"), "21612.90")
        self.assert_money(self.gl(ctx.company, "4210"), "-16612.90")
        self.assert_cash_matches_gl(ctx, "195000")

        self.assert_statements_before_close(
            ctx,
            revenue="16612.90",
            other_expenses="21612.90",
            net="-5000",
            assets="195000",
        )
        self.close_and_assert_carry(ctx, net="-5000", assets="195000", revenue="16612.90", other_expenses="21612.90")


@override_settings(TEST_TODAY=datetime.date(YEAR, 12, 31))
# «النهاردة» داخل سنة السيناريو: عكس قيد يقع في فترة العكس، ولو كان
# اليوم في سنة تالية لخرج أثر العكس من قائمة دخل السنة المختبرة.
class AccrualsPrepaymentsScenarioTests(ActivityScenarioBase):
    def test_recognition_partial_full_reversal_period_effect_and_closing(self):
        ctx = self.make_company(opening="100000")
        expense = get_account(ctx.company, "6000")
        accrual = self.post_ok(
            ctx,
            "/api/accruals/accruals/",
            {
                "expense_account": expense.pk,
                "amount": "12000",
                "description": "إيجار يناير",
                "due_date": f"{YEAR}-01-31",
                "record_date": f"{YEAR}-01-10",
            },
            status=201,
        )
        self.post_ok(
            ctx,
            f"/api/accruals/accruals/{accrual['id']}/pay/",
            {"treasury_account": ctx.cash.pk, "amount": "5000", "payment_date": f"{YEAR}-01-20"},
            status=201,
        )
        self.assert_money(self.gl(ctx.company, "2120"), "-7000")
        self.post_ok(
            ctx,
            f"/api/accruals/accruals/{accrual['id']}/pay/",
            {"treasury_account": ctx.cash.pk, "amount": "7000", "payment_date": f"{YEAR}-01-25"},
            status=201,
        )

        # استحقاق آخر يُعكس تسجيله في فترته، فلا يترك مصروفًا أو التزامًا.
        reversed_accrual = self.post_ok(
            ctx,
            "/api/accruals/accruals/",
            {
                "expense_account": expense.pk,
                "amount": "3000",
                "description": "استحقاق ملغي",
                "due_date": f"{YEAR}-02-28",
                "record_date": f"{YEAR}-02-01",
            },
            status=201,
        )
        self.post_ok(ctx, f"/api/accruals/accruals/{reversed_accrual['id']}/reverse/")

        prepayment = self.post_ok(
            ctx,
            "/api/accruals/prepayments/",
            {
                "expense_account": expense.pk,
                # ربع سنة فقط: أقساطه كلها مستحقة ومرحّلة قبل الإقفال،
                # فلا يمنعه مانع الاستهلاك المستحق (fixes23).
                "total_amount": "3000",
                "months": 3,
                "start_month": f"{YEAR}-01-01",
                "description": "إيجار مقدم ربع سنة",
                "treasury_account": ctx.cash.pk,
                "record_date": f"{YEAR}-01-02",
            },
            status=201,
        )
        amortizations = {}
        for month in (1, 2, 3):
            amortizations[month] = self.post_ok(
                ctx,
                f"/api/accruals/prepayments/{prepayment['id']}/amortize/",
                {"year": YEAR, "month": month},
                status=201,
            )
        # عكس قسط مارس ثم إعادة استهلاكه: أثر الفترة يبقى 1000 لا 2000.
        self.post_ok(ctx, f"/api/accruals/amortizations/{amortizations[3]['id']}/reverse/")
        self.assert_money(self.gl(ctx.company, "1300"), "1000")
        self.assert_money(self.gl(ctx.company, "6000"), "14000")
        self.post_ok(
            ctx,
            f"/api/accruals/prepayments/{prepayment['id']}/amortize/",
            {"year": YEAR, "month": 3},
            status=201,
        )

        self.assert_money(self.gl(ctx.company, "2120"), "0")
        self.assert_money(self.gl(ctx.company, "1300"), "0")
        self.assert_money(self.gl(ctx.company, "6000"), "15000")
        self.assert_cash_matches_gl(ctx, "85000")
        self.assert_statements_before_close(
            ctx,
            revenue="0",
            other_expenses="15000",
            net="-15000",
            assets="85000",
        )
        self.close_and_assert_carry(ctx, net="-15000", assets="85000", other_expenses="15000")


class HrPayrollScenarioTests(ActivityScenarioBase):
    def test_two_cycles_payment_liability_settlement_tax_insurance_and_closing(self):
        ctx = self.make_company(opening="200000")
        seed_company_hr_defaults(ctx.company)
        ruleset = PayrollRuleSet.objects.get(company=ctx.company)
        # القواعد المبذورة تبدأ من تاريخ اليوم، وسنة السيناريو نسبية
        # (السنة الماضية) — تُوسَّع لتغطي دورات السيناريو.
        ruleset.effective_from = datetime.date(YEAR - 1, 1, 1)
        ruleset.effective_to = datetime.date(YEAR, 12, 31)
        ruleset.save(update_fields=["effective_from", "effective_to"])
        employee = Employee.objects.create(
            company=ctx.company,
            code="SCN-E001",
            full_name_ar="موظف سيناريو",
            branch=ctx.branch,
            hire_date=datetime.date(YEAR - 1, 1, 1),
            basic_salary=Decimal("30000"),
            currency=ctx.company.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(employee)

        def posted_cycle(period_start, period_end, payment_date):
            cycle = self.post_ok(
                ctx,
                "/api/hr/payroll-cycles/",
                {
                    "period_start": str(period_start),
                    "period_end": str(period_end),
                    "payment_date": str(payment_date),
                    "rule_set": ruleset.pk,
                },
                status=201,
            )
            for action in ("calculate", "send_to_review", "approve", "post"):
                if action == "approve":
                    # لا يعتمد منشئ الدورة دورته بنفسه.
                    approver = User.objects.create_user(
                        username=f"approver-{cycle['id']}",
                        password="test-pass-123",
                        role=User.Role.ADMIN,
                        company=ctx.company,
                        branch=ctx.branch,
                    )
                    assign_role(approver, ctx.roles["admin"], ctx.company, ctx.branch)
                    ctx.client.force_authenticate(user=approver)
                self.post_ok(ctx, f"/api/hr/payroll-cycles/{cycle['id']}/{action}/")
                ctx.client.force_authenticate(user=ctx.admin)
            return cycle["id"]

        january = posted_cycle(
            datetime.date(YEAR, 1, 1),
            datetime.date(YEAR, 1, 31),
            datetime.date(YEAR, 2, 5),
        )
        self.post_ok(ctx, f"/api/hr/payroll-cycles/{january}/pay/", {"treasury_account": ctx.cash.pk})

        posted_cycle(
            datetime.date(YEAR, 2, 1),
            datetime.date(YEAR, 2, 28),
            datetime.date(YEAR, 3, 5),
        )
        # الدورة الثانية تُسدد من مسار تسوية الالتزام بلا ربط بالدورة:
        # ربط تسوية بدورة مرحّلة وغير مصروفة مرفوض (HR-01) لأن صرفها من
        # شاشة الدورة يصرف الصافي نفسه، والتسوية غير المرتبطة تبقى مسموحة
        # بالرصيد المستحق.
        self.post_ok(
            ctx,
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": ctx.cash.pk,
                "amount": "23472.27",
                "settlement_date": f"{YEAR}-03-06",
                "description": "تسوية صافي مرتبات فبراير",
            },
            status=201,
        )

        # كل شهر: مرتب 30000، صاحب عمل 3131.25، ضريبة 4690.73،
        # تأمينات 4968.25، صافي 23472.27.
        self.assert_money(self.gl(ctx.company, "6200"), "60000")
        self.assert_money(self.gl(ctx.company, "6210"), "6262.50")
        self.assert_money(self.gl(ctx.company, "2200"), "0")
        self.assert_money(self.gl(ctx.company, "2110"), "-9381.46")
        self.assert_money(self.gl(ctx.company, "2210"), "-9936.50")
        self.assert_cash_matches_gl(ctx, "153055.46")
        # سيناريو مرتبات: مخصص الإجازات يُرحَّل فعلاً قبل الإقفال — تأكيد
        # تجاوزه هنا كان هيخفي 42 ألف من قائمة الدخل في التست نفسه.
        provision = self.post_ok(ctx, "/api/hr/employees/leave-provision/", {"as_of": f"{YEAR}-12-31"}, status=200)
        self.assertIsNotNone(provision["entry_id"])
        provision_entry = JournalEntry.objects.get(pk=provision["entry_id"])
        # المبلغ من القيد نفسه لا رقم مكتوب بالإيد: مجموع مدين مصروف الإجازات
        # (6200) في قيد المخصص، ويُقارن بعده برصيد الحساب وبالمخصص (2120).
        provision_amount = provision_entry.lines.filter(account__code="6200").aggregate(total=Sum("debit"))[
            "total"
        ] or Decimal("0")
        self.assertGreater(provision_amount, Decimal("0"))
        self.assert_money(self.gl(ctx.company, "6200"), Decimal("60000") + provision_amount)
        self.assert_money(self.gl(ctx.company, "2120"), -provision_amount)
        # الأرقام المشتقة من القيد: المصروف +42,000 والصافي −42,000 والالتزام +42,000.
        other_expenses = Decimal("66262.50") + provision_amount
        net = Decimal("-66262.50") - provision_amount
        liabilities = Decimal("19317.96") + provision_amount
        self.assert_statements_before_close(
            ctx,
            revenue="0",
            other_expenses=other_expenses,
            net=net,
            assets="153055.46",
            liabilities=liabilities,
        )
        self.close_and_assert_carry(
            ctx,
            net=net,
            assets="153055.46",
            liabilities=liabilities,
            other_expenses=other_expenses,
            # السيناريو مش عن المرتبات — الموظف متعيّن بلا دورة مرتبات، فالتجاوز مقصود هنا.
            confirm_no_payroll_months=[f"{YEAR}-{m:02d}" for m in range(3, 13)],
        )


class TransportScenarioTests(ActivityScenarioBase):
    def test_waybill_invoice_owner_settlement_insurance_withholding_and_closing(self):
        ctx = self.make_company(activities=("logistics", "retail"), opening="100000")
        shipper = Customer.objects.create(company=ctx.company, name="شركة الشحن")
        owner = Supplier.objects.create(company=ctx.company, name="صاحب العربية")
        delegate = Employee.objects.create(
            company=ctx.company,
            code="SCN-DEL",
            full_name_ar="مندوب الشركة",
            branch=ctx.branch,
            hire_date=datetime.date(YEAR - 1, 1, 1),
            status="active",
        )
        self.post_ok(
            ctx,
            "/api/logistics/shipper-profiles/",
            {"customer": shipper.pk, "delegate": delegate.pk},
            status=201,
        )
        vehicle = self.post_ok(
            ctx,
            "/api/logistics/vehicles/",
            {"owner": owner.pk, "branch": ctx.branch.pk, "plate_number": "سيناريو 1", "vehicle_type": "تريلا"},
            status=201,
        )
        driver = self.post_ok(
            ctx,
            "/api/logistics/drivers/",
            {"owner": owner.pk, "vehicle": vehicle["id"], "branch": ctx.branch.pk, "name": "سائق سيناريو"},
            status=201,
        )
        self.post_ok(
            ctx,
            "/api/logistics/route-prices/",
            {
                "branch": ctx.branch.pk,
                "shipper": shipper.pk,
                "origin": "القاهرة",
                "destination": "الإسكندرية",
                "vehicle_type": "تريلا",
                "price": "10000",
                "effective_from": f"{YEAR}-01-01",
            },
            status=201,
        )
        self.post_ok(
            ctx,
            "/api/logistics/owner-agreements/",
            {
                "owner": owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
            },
            status=201,
        )
        waybill = self.post_ok(
            ctx,
            "/api/logistics/waybills/",
            {
                "branch": ctx.branch.pk,
                "shipper": shipper.pk,
                "owner": owner.pk,
                "vehicle": vehicle["id"],
                "driver": driver["id"],
                "origin": "القاهرة",
                "destination": "الإسكندرية",
                "pickup_date": f"{YEAR}-01-10",
                "cargo_description": "بضاعة سيناريو",
                "pieces": "10",
                "weight": "5000",
                "owner_price": "9000",
                "pricing_mode": "SPREAD",
            },
            status=201,
        )
        for payload in (
            {
                "kind": "ROAD_SCALE",
                "description": "ميزان طريق",
                "amount": "200",
                "bearer": "CLIENT",
                "charge_date": f"{YEAR}-01-10",
                "paid_by": "DRIVER",
                "reimburse_to": "OWNER_DRIVER",
            },
            {
                "kind": "OVERNIGHT",
                "description": "مبيت",
                "amount": "300",
                "bearer": "USER",
                "charge_date": f"{YEAR}-01-10",
                "paid_by": "DRIVER",
                "reimburse_to": "OWNER_DRIVER",
            },
        ):
            self.post_ok(
                ctx,
                "/api/logistics/waybill-additions/",
                {"waybill": waybill["id"], **payload},
                status=201,
            )
        self.post_ok(ctx, f"/api/logistics/waybills/{waybill['id']}/confirm/")
        self.post_ok(ctx, f"/api/logistics/waybills/{waybill['id']}/start-transit/")
        delivered = self.post_ok(
            ctx,
            f"/api/logistics/waybills/{waybill['id']}/deliver/",
            {"delivery_date": f"{YEAR}-01-12"},
        )
        self.assert_money(delivered["grand_total"], "10200")
        self.assert_money(delivered["owner_gross"], "9500")
        self.assert_money(delivered["profit_amount"], "700")
        # قبل الفوترة: التكلفة والإيراد غير المفوتر مثبتان عند التسليم.
        self.assert_money(self.gl(ctx.company, "1220"), "0")
        self.assert_money(self.gl(ctx.company, "6100"), "9500")
        self.assert_money(self.gl(ctx.company, "1230"), "10200")
        self.assert_money(self.gl(ctx.company, "4010"), "-10200")
        self.assert_money(self.gl(ctx.company, "2000"), "-9500")

        invoice = self.post_ok(
            ctx,
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [waybill["id"]], "invoice_date": f"{YEAR}-01-15"},
            status=201,
        )
        self.assert_money(invoice["total"], "10200")
        self.post_sales_invoice(ctx, invoice["id"])
        self.customer_receipt(ctx, shipper, "10200", datetime.date(YEAR, 1, 20))

        settlement = self.post_ok(
            ctx,
            "/api/logistics/owner-settlements/",
            {
                "branch": ctx.branch.pk,
                "owner": owner.pk,
                "waybill_ids": [waybill["id"]],
                "settlement_date": f"{YEAR}-01-25",
                "treasury_account": ctx.cash.pk,
            },
            status=201,
        )
        self.assert_money(settlement["withholding_total"], "475")
        # 9500 − تأمين 475 − خصم منبع 95 (١٪) = 8930 نقدًا.
        self.assert_money(settlement["wht_amount"], "95")
        self.assert_money(settlement["net_paid"], "8930")
        self.assert_money(self.gl(ctx.company, "2320"), "-475")
        self.assert_money(self.gl(ctx.company, "2130"), "-95")

        release = self.post_ok(
            ctx,
            "/api/logistics/insurance-releases/",
            {
                "owner": owner.pk,
                "amount": "475",
                "release_date": f"{YEAR}-01-31",
                "treasury_account": ctx.cash.pk,
            },
            status=201,
        )
        self.assert_money(release["insurance_balance"], "0")
        self.assert_money(customer_outstanding(ctx.company, shipper), "0")
        self.assert_money(self.gl(ctx.company, "1100"), "0")
        self.assert_money(self.gl(ctx.company, "2000"), "0")
        self.assert_money(self.gl(ctx.company, "1220"), "0")
        self.assert_money(self.gl(ctx.company, "2320"), "0")
        # خصم المنبع لم يُورَّد بعد: التزام قائم حتى تسوية خصم المنبع.
        self.assert_money(self.gl(ctx.company, "2130"), "-95")
        self.assert_money(self.gl(ctx.company, "4000"), "-10200")
        self.assert_money(self.gl(ctx.company, "6100"), "9500")
        self.assert_cash_matches_gl(ctx, "100795")
        self.assert_statements_before_close(
            ctx,
            revenue="10200",
            other_expenses="9500",
            net="700",
            assets="100795",
            # التزام قائم: خصم منبع ٩٥ محتجز ولم يُورَّد بعد.
            liabilities="95",
        )
        # السيناريو مش عن المرتبات — الموظف متعيّن بلا دورة مرتبات، فالتجاوز مقصود هنا.
        self.close_and_assert_carry(
            ctx,
            net="700",
            assets="100795",
            liabilities="95",
            revenue="10200",
            other_expenses="9500",
            confirm_no_payroll_months=[f"{YEAR}-{m:02d}" for m in range(1, 13)],
        )


class MedicalScenarioTests(ActivityScenarioBase):
    def test_visit_prescription_partial_claim_collections_and_closing(self):
        ctx = self.make_company(activities=("medical", "retail"), opening="100000")
        supplier = create_supplier_with_opening(company=ctx.company, name="مورد أدوية", opening_balance=0)
        product = Product.objects.create(
            company=ctx.company,
            name="دواء سيناريو",
            sku="SCN-MED",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.purchase_product(
            ctx,
            supplier,
            product,
            quantity="10",
            unit_cost="50",
            date=datetime.date(YEAR, 1, 5),
        )
        doctor = Employee.objects.create(
            company=ctx.company,
            code="SCN-DOC",
            full_name_ar="طبيب سيناريو",
            branch=ctx.branch,
            hire_date=datetime.date(YEAR - 1, 1, 1),
        )
        patient = self.post_ok(
            ctx,
            "/api/medical/patients/",
            {
                "name": "مريض سيناريو",
                "insurance_company": "شركة تأمين",
                "insurance_coverage_pct": "70",
            },
            status=201,
        )
        visit = self.post_ok(
            ctx,
            "/api/medical/visits/",
            {
                "branch": ctx.branch.pk,
                "patient": patient["id"],
                "doctor": doctor.pk,
                "visit_date": f"{YEAR}-01-10",
                "diagnosis": "تشخيص سيناريو",
            },
            status=201,
        )
        lab = self.post_ok(
            ctx,
            "/api/medical/lab-orders/",
            {"visit": visit["id"], "kind": "LAB", "test_name": "تحليل", "price": "150"},
            status=201,
        )
        # سياسة الفوترة: لا يُفوتر إلا التحليل المنفَّذ (RESULT_READY).
        self.post_ok(ctx, f"/api/medical/lab-orders/{lab['id']}/record_result/", {"result_text": "طبيعي"})
        prescription = self.post_ok(
            ctx,
            "/api/medical/prescriptions/",
            {
                "visit": visit["id"],
                "lines": [
                    {
                        "product": product.pk,
                        "dosage": "قرص",
                        "duration": "5 أيام",
                        "quantity": "2",
                    }
                ],
            },
            status=201,
        )
        # الصرف يُرحَّل بتاريخ الصرف الفعلي (MD-02) لا تاريخ الزيارة؛
        # السيناريو في سنة 2027 والتنفيذ اليوم، فيُثبَّت تاريخ الصرف على
        # تاريخ الزيارة حتى تبقى الدورة كلها داخل سنتها.
        # الساعة في `medical.services` بقت `clock_today()` (كونسول الساعة الموحّد)
        # ولا يوجد `timezone` في الموديول، فـpatch على `timezone.localdate` صار
        # AttributeError. التثبيت الصحيح هو نفس مفتاح المشروع: TEST_TODAY.
        with override_settings(TEST_TODAY=datetime.date(YEAR, 1, 10)):
            self.post_ok(ctx, f"/api/medical/prescriptions/{prescription['id']}/dispense/")
        invoice = self.post_ok(
            ctx,
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "200", "invoice_date": f"{YEAR}-01-10"},
            status=201,
        )
        posted = self.post_ok(ctx, f"/api/medical/visit-invoices/{invoice['id']}/post/")
        self.assert_money(posted["total_amount"], "550")
        self.assert_money(posted["patient_share"], "165")
        self.assert_money(posted["insurance_share"], "385")

        claim = self.post_ok(ctx, f"/api/medical/visit-invoices/{invoice['id']}/submit_claim/", status=201)
        decided = self.post_ok(
            ctx,
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
        )
        self.assert_money(decided["approved_amount"], "200")
        # المرفوض 185 يعود على المريض: حصته 350 والتأمين 200.
        for kind, amount, day in (("PATIENT", "350", 15), ("INSURANCE", "200", 16)):
            self.post_ok(
                ctx,
                f"/api/medical/visit-invoices/{invoice['id']}/collect/",
                {
                    "branch": ctx.branch.pk,
                    "treasury_account": ctx.cash.pk,
                    "kind": kind,
                    "payment_date": f"{YEAR}-01-{day}",
                    "amount": amount,
                },
                status=201,
            )
        self.supplier_payment(ctx, supplier, "500", datetime.date(YEAR, 1, 20))

        stock = Stock.objects.get(company=ctx.company, branch=ctx.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("8.000"))
        self.assert_money(stock_value(ctx.company, ctx.branch, product), "400")
        self.assert_money(supplier_outstanding(ctx.company, supplier), "0")
        self.assert_money(self.gl(ctx.company, "1100"), "0")
        self.assert_money(self.gl(ctx.company, "1120"), "0")
        self.assert_money(self.gl(ctx.company, "2000"), "0")
        self.assert_money(self.gl(ctx.company, "1200"), "400")
        self.assert_money(self.gl(ctx.company, "4310"), "-550")
        self.assert_money(self.gl(ctx.company, "5000"), "100")
        self.assert_cash_matches_gl(ctx, "100050")
        self.assert_statements_before_close(
            ctx,
            revenue="550",
            cogs="100",
            net="450",
            assets="100450",
        )
        # السيناريو مش عن المرتبات — الموظف متعيّن بلا دورة مرتبات، فالتجاوز مقصود هنا.
        self.close_and_assert_carry(
            ctx,
            net="450",
            assets="100450",
            revenue="550",
            cogs="100",
            confirm_no_payroll_months=[f"{YEAR}-{m:02d}" for m in range(1, 13)],
        )


@override_settings(TEST_TODAY=datetime.date(YEAR, 12, 31))
# «النهاردة» داخل سنة السيناريو: إنجاز أمر الشغل ينقل تكلفته لقيد
# بتاريخ اليوم؛ لو كان اليوم في سنة تالية لخرجت التكلفة من قائمة الدخل.
class ServicesScenarioTests(ActivityScenarioBase):
    def test_contract_materials_invoice_subscription_cycle_and_closing(self):
        ctx = self.make_company(activities=("services", "retail"), opening="100000")
        warehouse = Warehouse.objects.create(
            company=ctx.company,
            branch=ctx.branch,
            code="MAIN",
            name="المخزن الرئيسي",
            is_default=True,
        )
        customer = Customer.objects.create(company=ctx.company, name="عميل خدمات")
        supplier = create_supplier_with_opening(company=ctx.company, name="مورد قطع غيار", opening_balance=0)
        technician = Employee.objects.create(
            company=ctx.company,
            code="SCN-TECH",
            full_name_ar="فني سيناريو",
            branch=ctx.branch,
            hire_date=datetime.date(YEAR - 1, 1, 1),
            status="active",
        )
        product = Product.objects.create(
            company=ctx.company,
            name="قطعة غيار",
            sku="SCN-PART",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="FIFO",
        )
        self.purchase_product(
            ctx,
            supplier,
            product,
            quantity="10",
            unit_cost="50",
            date=datetime.date(YEAR, 1, 5),
        )

        def contract(**overrides):
            payload = {
                "branch": ctx.branch.pk,
                "customer": customer.pk,
                "title": "عقد صيانة",
                "service_type": "صيانة",
                "category": "دورية",
                "start_date": f"{YEAR}-01-01",
                "billing_mode": "ONE_OFF",
                "price": "500",
                "hourly_rate": "100",
                "tax_rate": "0",
            }
            payload.update(overrides)
            created = self.post_ok(ctx, "/api/services/contracts/", payload, status=201)
            self.post_ok(ctx, f"/api/services/contracts/{created['id']}/activate/")
            return created

        def completed_order(*, contract_id, scheduled, amount, quantity, issue_date):
            order = self.post_ok(
                ctx,
                "/api/services/orders/",
                {
                    "contract": contract_id,
                    "customer": None,
                    "branch": None,
                    "title": "أمر شغل سيناريو",
                    "scheduled_date": str(scheduled),
                    "amount": str(amount),
                    "hourly_rate": "0",
                    "checklist": [{"title": "فحص", "done": True}],
                },
                status=201,
            )
            self.post_ok(
                ctx,
                "/api/services/materials/",
                {
                    "order": order["id"],
                    "product": product.pk,
                    "warehouse": warehouse.pk,
                    "quantity": str(quantity),
                },
                status=201,
            )
            self.post_ok(ctx, f"/api/services/orders/{order['id']}/assign/", {"technician": technician.pk})
            self.post_ok(ctx, f"/api/services/orders/{order['id']}/start/")
            # صرف الخامة بتاريخها الفعلي داخل السنة قبل الإنجاز، حتى لا
            # يعتمد قيد التكلفة على تاريخ تشغيل الاختبار.
            self.post_ok(
                ctx,
                f"/api/services/orders/{order['id']}/consume-materials/",
                {"issue_date": str(issue_date)},
            )
            # تاريخ الإنجاز المحاسبي صريح: الأمر اتنفّذ في التاريخ اللي
            # بيمثّله السيناريو، لا في «النهاردة» المثبَّتة على آخر السنة.
            self.post_ok(
                ctx,
                f"/api/services/orders/{order['id']}/complete/",
                {"actual_hours": "2", "completion_notes": "تم", "completed_date": str(issue_date)},
            )
            return order

        one_off = contract()
        order = completed_order(
            contract_id=one_off["id"],
            scheduled=datetime.date(YEAR, 1, 10),
            amount="500",
            quantity="2",
            issue_date=datetime.date(YEAR, 1, 10),
        )
        invoice = self.post_ok(
            ctx,
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": f"{YEAR}-01-15"},
            status=201,
        )
        self.assert_money(invoice["total"], "660")
        self.post_sales_invoice(ctx, invoice["id"])
        self.customer_receipt(ctx, customer, "660", datetime.date(YEAR, 1, 20))

        monthly = contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=f"{YEAR}-02-01",
            billing_day=1,
        )
        # الأثر (إنشاء أمر الاشتراك) هو المقصود؛ المرجع غير مستخدم بعدها.
        completed_order(
            contract_id=monthly["id"],
            scheduled=datetime.date(YEAR, 2, 10),
            amount="0",
            quantity="1",
            issue_date=datetime.date(YEAR, 2, 10),
        )
        # دورة الاشتراك تختار الأوامر بتاريخ الإنجاز المحاسبي، وقد أُدخل
        # صراحةً في أمر الإنجاز أعلاه — فلا حاجة للكتابة المباشرة في القاعدة.
        cycle = self.post_ok(
            ctx,
            f"/api/services/contracts/{monthly['id']}/generate-cycle/",
            {"period": f"{YEAR}-02-10", "invoice_date": f"{YEAR}-02-28"},
            status=201,
        )
        # اشتراك 3000 + خامة 80 + أجرة ساعتين 200 = 3280.
        self.assert_money(cycle["invoice_total"], "3280")
        self.post_sales_invoice(ctx, cycle["sales_invoice"])
        self.customer_receipt(ctx, customer, "3280", datetime.date(YEAR, 3, 5))
        self.supplier_payment(ctx, supplier, "500", datetime.date(YEAR, 3, 6))

        stock = Stock.objects.get(
            company=ctx.company,
            branch=ctx.branch,
            warehouse=warehouse,
            product=product,
        )
        self.assertEqual(stock.quantity, Decimal("7.000"))
        self.assert_money(stock_value(ctx.company, ctx.branch, product), "350")
        self.assert_money(customer_outstanding(ctx.company, customer), "0")
        self.assert_money(supplier_outstanding(ctx.company, supplier), "0")
        self.assert_money(self.gl(ctx.company, "1100"), "0")
        self.assert_money(self.gl(ctx.company, "2000"), "0")
        self.assert_money(self.gl(ctx.company, "1200"), "350")
        # إيراد الخدمات يُرحَّل على 4100 «إيرادات الخدمات» لا 4000 «إيرادات
        # المبيعات»: بند فاتورة الخدمة بيتبني على منتج الخدمة وربطه بحساب
        # الخدمات. كان التوقع على 4000 فيقرأ صفرًا مهما صحّ الترحيل.
        self.assert_money(self.gl(ctx.company, "4100"), "-3940")
        self.assert_money(self.gl(ctx.company, "5000"), "150")
        self.assert_cash_matches_gl(ctx, "103440")
        self.assert_statements_before_close(
            ctx,
            revenue="3940",
            cogs="150",
            net="3790",
            assets="103790",
        )
        # السيناريو مش عن المرتبات — الموظف متعيّن بلا دورة مرتبات، فالتجاوز مقصود هنا.
        self.close_and_assert_carry(
            ctx,
            net="3790",
            assets="103790",
            revenue="3940",
            cogs="150",
            confirm_no_payroll_months=[f"{YEAR}-{m:02d}" for m in range(1, 13)],
        )


class GeneralClosingScenarioTests(ActivityScenarioBase):
    # «النهاردة» مثبتة في ٢٠٢٧-٠١-٢٠: حركة السنة الجديدة مؤرَّخة ١٠ يناير،
    # وفي أول يناير تكون مستقبلية فيرفضها الحارس.
    @override_settings(TEST_TODAY=datetime.date(2027, 1, 20))
    def test_close_reopen_guard_reclose_and_new_year_carry(self):
        ctx = self.make_company(opening="100000")
        post_treasury_transaction(
            company=ctx.company,
            treasury_account=ctx.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("20000"),
            transaction_date=datetime.date(YEAR, 1, 10),
            description="إيراد نقدي",
            counterpart_account=get_account(ctx.company, "4000"),
            created_by=ctx.admin,
        )
        post_treasury_transaction(
            company=ctx.company,
            treasury_account=ctx.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(YEAR, 2, 10),
            description="مصروف نقدي",
            counterpart_account=get_account(ctx.company, "6000"),
            created_by=ctx.admin,
        )
        post_journal(
            company=ctx.company,
            entry_date=datetime.date(YEAR, 3, 1),
            description="مصروف مستحق مرحل للسنة التالية",
            lines=[
                {"account": "6000", "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": "2120", "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            source_type="scenario_accrual",
            created_by=ctx.admin,
        )
        self.assert_cash_matches_gl(ctx, "115000")
        self.assert_statements_before_close(
            ctx,
            revenue="20000",
            other_expenses="8000",
            net="12000",
            assets="115000",
            liabilities="3000",
        )

        fiscal_year = FiscalYear.objects.get(company=ctx.company, name=str(YEAR))
        with self.assertRaises(ValueError):
            reopen_fiscal_year(ctx.company, fiscal_year, user=ctx.admin)
        self.assertEqual(pre_close_check(ctx.company, fiscal_year), [])
        close_fiscal_year(ctx.company, fiscal_year, user=ctx.admin)
        fiscal_year.refresh_from_db()
        self.assertTrue(fiscal_year.is_closed)
        with self.assertRaises(ValueError):
            close_fiscal_year(ctx.company, fiscal_year, user=ctx.admin)
        with self.assertRaises(ValueError):
            post_journal(
                company=ctx.company,
                entry_date=datetime.date(YEAR, 6, 15),
                description="ترحيل داخل سنة مقفلة",
                lines=[
                    {"account": "6000", "debit": Decimal("1"), "credit": Decimal("0")},
                    {"account": "1000", "debit": Decimal("0"), "credit": Decimal("1")},
                ],
                created_by=ctx.admin,
            )

        # إعادة الفتح تعيد الإيراد والمصروف داخل السنة نفسها، ثم يعاد
        # الإقفال من جديد بلا ازدواج في الأرباح المرحلة.
        reopen_fiscal_year(ctx.company, fiscal_year, user=ctx.admin)
        fiscal_year.refresh_from_db()
        self.assertFalse(fiscal_year.is_closed)
        self.assert_statements_before_close(
            ctx,
            revenue="20000",
            other_expenses="8000",
            net="12000",
            assets="115000",
            liabilities="3000",
        )
        close_fiscal_year(ctx.company, fiscal_year, user=ctx.admin)

        sheet = balance_sheet(ctx.company, NEXT_JAN_1)
        self.assertTrue(sheet["balanced"], sheet)
        self.assert_money(sheet["assets"], "115000")
        self.assert_money(sheet["liabilities"], "3000")
        self.assert_money(sheet["equity"], "112000")
        self.assert_money(sheet["net_income"], "0")

        post_treasury_transaction(
            company=ctx.company,
            treasury_account=ctx.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("1000"),
            transaction_date=datetime.date(YEAR + 1, 1, 10),
            description="إيراد السنة الجديدة",
            counterpart_account=get_account(ctx.company, "4000"),
            created_by=ctx.admin,
        )
        self.assert_journals_balanced(ctx.company)
        self.assert_trial_balance(ctx.company, as_of=datetime.date(YEAR + 1, 1, 31))
        new_year = income_statement(
            ctx.company,
            NEXT_JAN_1,
            datetime.date(YEAR + 1, 12, 31),
        )
        self.assert_money(new_year["revenue"], "1000")
        self.assert_money(new_year["net_income"], "1000")
        sheet = balance_sheet(ctx.company, datetime.date(YEAR + 1, 1, 31))
        self.assertTrue(sheet["balanced"], sheet)
        self.assert_money(sheet["assets"], "116000")
        self.assert_money(sheet["liabilities"], "3000")
        self.assert_money(sheet["equity"], "112000")
        self.assert_money(sheet["net_income"], "1000")
        self.assert_money(sheet["total_equity"], "113000")
        self.assert_cash_matches_gl(ctx, "116000")
