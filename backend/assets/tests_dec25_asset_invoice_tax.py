"""بند ٢ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): ضريبة فاتورة الأصل.

قبل الإصلاح: فاتورة اقتناء الأصل تُنشأ بـ tax_total = 0 ويُقيَّد إجماليها
كله على حساب الأصل — أصل بـ 11,400 شاملًا 14% يصير تكلفته 11,400، وضريبة
المدخلات 1,400 تضيع من 2100 ومن الإقرار، والإهلاك على أساس مضخَّم.

بعد الإصلاح: الصافي تكلفة (10,000)، والضريبة مدين 2100 (1,400)، والمورّد
دائن بالإجمالي (11,400).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from approvals.models import FinancialApprovalRequest
from approvals.tests import make_company
from assets.models import Asset, AssetCategory
from assets.services import acquire_asset_via_invoice
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice

D = Decimal


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    debit = sum((row.debit for row in rows), D("0"))
    credit = sum((row.credit for row in rows), D("0"))
    return (debit - credit).quantize(D("0.01"))


class AssetInvoiceTaxTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _, _ = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد أصل", opening_balance=0)
        category = AssetCategory.objects.create(company=self.company, code="CAT-TAX", name_ar="فئة")
        account = get_account(self.company, "1400")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code="AST-TAX",
            name_ar="أصل بضريبة",
            acquisition_date=datetime.date(2026, 2, 5),
            depreciation_start_date=datetime.date(2026, 2, 5),
            original_cost=D("10000"),
            useful_life_months=60,
            asset_account=account,
            accumulated_depreciation_account=account,
            depreciation_expense_account=account,
            disposal_gain_account=account,
            disposal_loss_account=account,
        )
        FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.ASSET_PURCHASE,
            document_id=self.asset.pk,
            document_number=self.asset.code,
            requested_amount=D("11400"),
            reason="اختبار",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.user,
        )

    def test_tax_is_split_out_of_the_asset_cost(self):
        invoice = acquire_asset_via_invoice(
            self.asset, supplier=self.supplier, amount="11400", tax_rate="14", user=self.user
        )
        self.assertEqual(invoice.subtotal, D("10000.00"))
        self.assertEqual(invoice.tax_total, D("1400.00"))
        self.assertEqual(invoice.total, D("11400.00"))
        # التكلفة المسجلة والإهلاك على الصافي.
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, D("10000.00"))
        # القيد: مدين أصل 10,000 · مدين 2100 1,400 · دائن مورد 11,400.
        self.assertEqual(gl(self.company, "1400"), D("10000.00"))
        self.assertEqual(gl(self.company, "2100"), D("1400.00"))
        self.assertEqual(gl(self.company, "2000"), D("-11400.00"))

    def _bare_asset(self, code, cost):
        account = get_account(self.company, "1400")
        return Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.asset.category,
            code=code,
            name_ar="أصل بلا ضريبة",
            acquisition_date=datetime.date(2026, 2, 5),
            depreciation_start_date=datetime.date(2026, 2, 5),
            original_cost=cost,
            useful_life_months=60,
            asset_account=account,
            accumulated_depreciation_account=account,
            depreciation_expense_account=account,
            disposal_gain_account=account,
            disposal_loss_account=account,
        )

    def test_without_a_rate_the_old_behaviour_is_kept(self):
        asset = self._bare_asset("AST-NOTAX", D("5000"))
        invoice = acquire_asset_via_invoice(asset, supplier=self.supplier, amount="5000", user=self.user)
        self.assertEqual(invoice.subtotal, D("5000.00"))
        self.assertEqual(invoice.tax_total, D("0.00"))
        self.assertEqual(gl(self.company, "1400"), D("5000.00"))
        self.assertEqual(gl(self.company, "2100"), D("0.00"))

    def test_tax_larger_than_the_invoice_is_refused(self):
        asset = self._bare_asset("AST-BAD", D("1000"))
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-ASSET-BAD",
            invoice_date=datetime.date(2026, 2, 5),
            subtotal=D("1000"),
            tax_total=D("2000"),
            total=D("1000"),
            asset=asset,
        )
        from purchasing.services import post_purchase_invoice

        with self.assertRaises(ValueError):
            post_purchase_invoice(invoice, user=self.user)


class AssetInvoiceForeignCurrencyTaxTests(TestCase):
    """فاتورة أصل بعملة أجنبية: الصافي والضريبة بالعملتين متسقين.

    قبل الإصلاح: `tax_total` كان يبقى بعملة الفاتورة (140 دولارًا) بينما
    `subtotal` و`total` بالأساسي، فـ subtotal + tax_total ≠ total وكل تقرير
    ضريبة يقرأ 140 بدل 7,000.
    """

    def setUp(self):
        from core.services import get_or_create_currency

        self.company, self.branch, self.user, _, _ = make_company()
        self.usd = get_or_create_currency("USD")
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد أجنبي", opening_balance=0)
        category = AssetCategory.objects.create(company=self.company, code="CAT-FX", name_ar="فئة أجنبية")
        account = get_account(self.company, "1400")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code="AST-FX",
            name_ar="أصل دولاري",
            acquisition_date=datetime.date(2026, 2, 5),
            depreciation_start_date=datetime.date(2026, 2, 5),
            original_cost=D("50000"),
            useful_life_months=60,
            asset_account=account,
            accumulated_depreciation_account=account,
            depreciation_expense_account=account,
            disposal_gain_account=account,
            disposal_loss_account=account,
        )
        FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.ASSET_PURCHASE,
            document_id=self.asset.pk,
            document_number=self.asset.code,
            requested_amount=D("570000"),
            reason="اختبار",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.user,
        )

    def test_foreign_currency_invoice_keeps_both_currencies_consistent(self):
        from purchasing.services import post_purchase_invoice

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-ASSET-FX",
            invoice_date=datetime.date(2026, 2, 5),
            subtotal=D("1000"),
            tax_total=D("140"),
            total=D("1140"),
            asset=self.asset,
            currency=self.usd,
            exchange_rate=D("50"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        # بالأساسي: 50,000 صافي + 1,400 ضريبة = 57,000.
        self.assertEqual(invoice.total, D("57000.00"))
        self.assertEqual(invoice.subtotal, D("50000.00"))
        self.assertEqual(invoice.tax_total, D("7000.00"))
        self.assertEqual(invoice.subtotal + invoice.tax_total, invoice.total)
        # بعملة الفاتورة.
        self.assertEqual(invoice.total_fc, D("1140.00"))
        self.assertEqual(invoice.subtotal_fc, D("1000.00"))
        self.assertEqual(invoice.tax_total_fc, D("140.00"))
        self.assertEqual(invoice.subtotal_fc + invoice.tax_total_fc, invoice.total_fc)
        self.assertEqual(gl(self.company, "1400"), D("50000.00"))
        self.assertEqual(gl(self.company, "2100"), D("7000.00"))
        self.assertEqual(gl(self.company, "2000"), D("-57000.00"))
