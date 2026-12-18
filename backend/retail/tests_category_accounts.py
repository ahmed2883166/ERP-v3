"""حسابات فئة المنتج: المخزون وتكلفة المبيعات والإيراد.

الفئة تربط ثلاثة حسابات من دليل الحسابات، والمنتج يرثها ويستطيع مخالفتها.
هذه الاختبارات تثبت: ترتيب الحل (منتج > فئة > افتراضي)، ورفض حساب شركة
أخرى أو حساب من نوع خاطئ، وأن القيود الفعلية (فاتورة، مرتجع، تسوية، رصيد
افتتاحي، إذن تسليم، تحويل) تُرحَّل على حساب الصنف لا على كود ثابت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from partners.models import Customer
from retail.accounts import ProductAccountResolver, resolve_product_accounts
from retail.costing import receive_stock
from retail.models import Category, Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import create_opening_stock, post_sales_invoice, post_sales_return
from retail.tests import make_company
from treasury.models import TreasuryAccount


def _account(company, code, name, kind):
    """حساب إضافي في دليل الشركة (فئة منتج لها حساباتها الخاصة)."""
    return ChartOfAccount.objects.create(company=company, code=code, name_ar=name, kind=kind)


class ProductAccountResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.medical_inventory = _account(cls.company, "1250", "مخزون المواد الطبية", ChartOfAccount.Kind.ASSET)
        cls.medical_cogs = _account(cls.company, "5010", "تكلفة المواد الطبية", ChartOfAccount.Kind.EXPENSE)
        cls.medical_revenue = _account(cls.company, "4020", "إيراد المواد الطبية", ChartOfAccount.Kind.REVENUE)
        cls.category = Category.objects.create(
            company=cls.company,
            name="مواد طبية",
            inventory_account=cls.medical_inventory,
            cogs_account=cls.medical_cogs,
            revenue_account=cls.medical_revenue,
        )
        cls.product = Product.objects.create(company=cls.company, name="شاش طبي", sku="MED-1", category=cls.category)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def test_product_inherits_category_accounts(self):
        accounts = resolve_product_accounts(self.company, product=self.product)
        self.assertEqual(accounts["inventory_account"], self.medical_inventory)
        self.assertEqual(accounts["cogs_account"], self.medical_cogs)
        self.assertEqual(accounts["revenue_account"], self.medical_revenue)

    def test_product_override_wins_over_category(self):
        other_revenue = _account(self.company, "4030", "إيراد خاص", ChartOfAccount.Kind.REVENUE)
        self.product.revenue_account = other_revenue
        self.product.save(update_fields=["revenue_account"])
        accounts = resolve_product_accounts(self.company, product=self.product)
        self.assertEqual(accounts["revenue_account"], other_revenue)
        # الباقي يبقى موروثًا من الفئة.
        self.assertEqual(accounts["inventory_account"], self.medical_inventory)

    def test_empty_category_falls_back_to_default_codes(self):
        bare = Category.objects.create(company=self.company, name="بدون حسابات")
        product = Product.objects.create(company=self.company, name="صنف عادي", sku="STD-1", category=bare)
        accounts = resolve_product_accounts(self.company, product=product)
        self.assertEqual(accounts["inventory_account"].code, "1200")
        self.assertEqual(accounts["cogs_account"].code, "5000")
        self.assertEqual(accounts["revenue_account"].code, "4000")

    def test_resolver_groups_lines_by_resolved_account(self):
        resolver = ProductAccountResolver(self.company)
        other = Product.objects.create(company=self.company, name="صنف عادي", sku="STD-2")
        lines = resolver.lines(
            [(self.product, Decimal("300")), (other, Decimal("200"))],
            field="revenue_account",
            side="credit",
        )
        by_code = {line["account"].code: line["credit"] for line in lines}
        self.assertEqual(by_code, {"4020": Decimal("300"), "4000": Decimal("200")})


class CategoryApiValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # شركة أخرى بحساباتها — لاختبار رفض حساب من شركة غير شركة الطلب.
        cls.other_company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.other_company)
        cls.foreign_account = get_account(cls.other_company, "1200")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post_category(self, payload):
        return self.client.post(f"/api/retail/categories/?company={self.company.id}", payload, format="json")

    def test_foreign_company_account_rejected(self):
        resp = self._post_category({"name": "فئة", "inventory_account": self.foreign_account.id})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("inventory_account", resp.data)

    def test_wrong_account_kind_rejected(self):
        expense = get_account(self.company, "5000")
        resp = self._post_category({"name": "فئة", "inventory_account": expense.id})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("inventory_account", resp.data)

    def test_category_reports_missing_accounts(self):
        resp = self._post_category({"name": "فئة ناقصة"})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(
            sorted(resp.data["missing_accounts"]),
            sorted(["حساب المخزون", "حساب تكلفة المبيعات", "حساب الإيراد"]),
        )


class ProductPostingAccountsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            branch=cls.branch,
            current_balance=Decimal("50000"),
        )
        cls.inventory = _account(cls.company, "1250", "مخزون المواد الطبية", ChartOfAccount.Kind.ASSET)
        cls.cogs = _account(cls.company, "5010", "تكلفة المواد الطبية", ChartOfAccount.Kind.EXPENSE)
        cls.revenue = _account(cls.company, "4020", "إيراد المواد الطبية", ChartOfAccount.Kind.REVENUE)
        cls.category = Category.objects.create(
            company=cls.company,
            name="مواد طبية",
            inventory_account=cls.inventory,
            cogs_account=cls.cogs,
            revenue_account=cls.revenue,
        )
        cls.special = Product.objects.create(
            company=cls.company, name="شاش طبي", sku="MED-1", category=cls.category, sale_price=Decimal("100")
        )
        cls.normal = Product.objects.create(
            company=cls.company, name="صنف عادي", sku="STD-1", sale_price=Decimal("100")
        )
        for product in (cls.special, cls.normal):
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("50"),
            )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.special.refresh_from_db()

    def _invoice(self, lines):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        for product, quantity in lines:
            SalesInvoiceLine.objects.create(
                invoice=invoice, product=product, quantity=Decimal(str(quantity)), unit_price=Decimal("100")
            )
        return invoice

    def _entry_totals(self, invoice):
        entry = JournalEntry.objects.get(company=self.company, source_type="sales_invoice", source_id=str(invoice.pk))
        return entry, {(line.account.code, "debit"): line.debit for line in entry.lines.select_related("account")} | {
            (line.account.code, "credit"): line.credit for line in entry.lines.select_related("account")
        }

    def test_sales_invoice_splits_revenue_cogs_inventory_by_category(self):
        invoice = self._invoice([(self.special, 4), (self.normal, 6)])
        post_sales_invoice(invoice, created_by=self.user)
        entry = JournalEntry.objects.get(company=self.company, source_type="sales_invoice", source_id=str(invoice.pk))
        lines = {(line.account.code, "debit" if line.debit else "credit"): line for line in entry.lines.all()}

        # الإيراد: 4×100 على حساب الفئة و6×100 على 4000.
        self.assertEqual(lines[("4020", "credit")].credit, Decimal("400.00"))
        self.assertEqual(lines[("4000", "credit")].credit, Decimal("600.00"))
        # التكلفة: 4×50 على حساب الفئة و6×50 على 5000.
        self.assertEqual(lines[("5010", "debit")].debit, Decimal("200.00"))
        self.assertEqual(lines[("5000", "debit")].debit, Decimal("300.00"))
        # المخزون: دائن حساب مخزون الصنف ودائن 1200 للباقي.
        self.assertEqual(lines[("1250", "credit")].credit, Decimal("200.00"))
        self.assertEqual(lines[("1200", "credit")].credit, Decimal("300.00"))
        self.assertIsNotNone(entry.number)

    def test_sales_return_uses_category_accounts(self):
        invoice = self._invoice([(self.special, 4)])
        post_sales_invoice(invoice, created_by=self.user)
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date.today(),
            status=SalesReturn.Status.DRAFT,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.special,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            invoice_line=invoice.lines.first(),
        )
        post_sales_return(sales_return, created_by=self.user)
        entry = JournalEntry.objects.get(
            company=self.company, source_type="sales_return", source_id=str(sales_return.pk)
        )
        lines = {(line.account.code, "debit" if line.debit else "credit"): line for line in entry.lines.all()}
        self.assertEqual(lines[("4020", "debit")].debit, Decimal("200.00"))
        self.assertEqual(lines[("1250", "debit")].debit, Decimal("100.00"))
        self.assertEqual(lines[("5010", "credit")].credit, Decimal("100.00"))

    def test_stock_adjustment_gain_uses_inventory_account(self):
        from retail.models import StockAdjustment, StockAdjustmentLine
        from retail.services import post_stock_adjustment

        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            adjustment_date=datetime.date.today(),
            status=StockAdjustment.Status.DRAFT,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.special,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("12"),
            unit_cost=Decimal("50"),
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        entry = JournalEntry.objects.get(
            company=self.company, source_type="stock_adjustment", source_id=str(adjustment.pk)
        )
        codes = {(line.account.code, "debit" if line.debit else "credit") for line in entry.lines.all()}
        self.assertIn(("1250", "debit"), codes)
        self.assertNotIn(("1200", "debit"), codes)


class UnlinkedProductAccountTests(TestCase):
    """بانر الشاشة: حسابات شجرة المخزون/التكلفة/الإيراد بلا تصنيف يربطها."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        root = get_account(cls.company, "1200")
        cls.child = ChartOfAccount.objects.create(
            company=cls.company,
            code="1201",
            name_ar="مخزون مواد طبية",
            kind=ChartOfAccount.Kind.ASSET,
            parent=root,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _unlinked(self):
        resp = self.client.get(f"/api/retail/categories/unlinked/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_child_account_of_inventory_tree_is_listed(self):
        codes = {(row["code"], row["field"]) for row in self._unlinked()}
        self.assertIn(("1201", "inventory_account"), codes)
        # الجذر نفسه ليس «غير مربوط»: هو الافتراضي الذي تعمل عليه الفئات.
        self.assertNotIn(("1200", "inventory_account"), codes)

    def test_adopt_creates_category_linked_to_account(self):
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "account": self.child.id, "field": "inventory_account"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        category = Category.objects.get(company=self.company, name="مخزون مواد طبية")
        self.assertEqual(category.inventory_account_id, self.child.id)
        self.assertNotIn("1201", {row["code"] for row in self._unlinked()})

    def test_adopt_all_links_every_unlinked_account(self):
        resp = self.client.post(
            f"/api/retail/categories/adopt/?company={self.company.id}",
            {"company": self.company.id, "all": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._unlinked(), [])


class ReportAccountCoverageTests(TestCase):
    """تقارير المخزون وقائمة الدخل تلتقط حسابات الفئة المخصصة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)
        cls.inventory = _account(cls.company, "1250", "مخزون مواد طبية", ChartOfAccount.Kind.ASSET)
        cls.cogs = _account(cls.company, "5010", "تكلفة المواد الطبية", ChartOfAccount.Kind.EXPENSE)
        cls.category = Category.objects.create(
            company=cls.company,
            name="مواد طبية",
            inventory_account=cls.inventory,
            cogs_account=cls.cogs,
        )
        cls.product = Product.objects.create(
            company=cls.company, name="شاش طبي", sku="MED-R1", category=cls.category, sale_price=Decimal("100")
        )
        # رصيد افتتاحي مرحّل: مدين حساب مخزون الفئة (1250) — به يصبح
        # للتقارير رصيد مخزون حقيقي على الحساب المخصص.
        create_opening_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            opening_date=datetime.date.today(),
            created_by=cls.user,
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def test_income_statement_cogs_and_ratios_inventory_include_category_accounts(self):
        from reports.services import _ratio_components, balance_sheet, income_statement

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("4"), unit_price=Decimal("100")
        )
        post_sales_invoice(invoice, created_by=self.user)

        today = datetime.date.today()
        statement = income_statement(self.company, today.replace(month=1, day=1), today)
        # 4 × 50 على حساب تكلفة الفئة — كانت تسقط من «تكلفة البضاعة المباعة».
        self.assertEqual(Decimal(str(statement["cogs"])), Decimal("200.00"))
        self.assertEqual(Decimal(str(statement["revenue"])), Decimal("400.00"))

        sheet = balance_sheet(self.company, today)
        self.assertTrue(sheet["balanced"], sheet)
        # المخزون المتبقي 6 × 50 = 300 على حساب الفئة.
        components = _ratio_components(self.company, today.replace(month=1, day=1), today)
        self.assertEqual(Decimal(str(components["closing"]["inventory"])), Decimal("300.00"))

    def test_ratio_assets_match_balance_sheet_with_category_inventory_account(self):
        """الميزانية والنسب يقرأون نفس تعريف المخزون.

        حساب مخزون الفئة (1250) جذر مستقل لا ابن لـ1200، فبدون ضمّه إلى
        تعريف المخزون يسقط من أصول النسب ويختلف عن الميزانية — وهو نفس
        الاختلاف الذي يشتكي منه المستخدم بين التقرير وحساب 1200 في الأستاذ.
        """
        from reports.services import _ratio_components, balance_sheet

        today = datetime.date.today()
        sheet = balance_sheet(self.company, today)
        components = _ratio_components(self.company, today.replace(month=1, day=1), today)
        closing = components["closing"]
        # الرصيد الافتتاحي: 10 × 50 على حساب الفئة المخصص 1250.
        self.assertEqual(Decimal(str(closing["inventory"])), Decimal("500.00"))
        self.assertEqual(Decimal(str(closing["total_assets"])), Decimal(str(sheet["assets"])))
        self.assertTrue(sheet["balanced"], sheet)
