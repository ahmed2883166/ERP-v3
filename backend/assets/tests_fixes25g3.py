"""fixes25 G3: بوابة اعتماد فاتورة اقتناء الأصل بالمبلغ الفعلي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.tests import make_company
from assets.models import Asset, AssetCategory
from assets.services import acquire_asset_via_invoice
from core.services import create_company_with_setup
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice


class AssetInvoiceApprovalAmountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _, _ = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        category = AssetCategory.objects.create(company=self.company, code="CAT-1", name_ar="فئة")
        account = get_account(self.company, "1400")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code="AST-1",
            name_ar="أصل",
            acquisition_date=datetime.date.today(),
            depreciation_start_date=datetime.date.today(),
            original_cost=Decimal("50000"),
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
            requested_amount=Decimal("50000"),
            reason="اختبار",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.user,
        )

    def test_invoice_above_approved_amount_refused(self):
        with self.assertRaises(ValueError):
            acquire_asset_via_invoice(self.asset, supplier=self.supplier, amount="65000", user=self.user)
        self.assertEqual(PurchaseInvoice.objects.filter(asset=self.asset).count(), 0)

    def test_invoice_within_approved_amount_passes_and_bad_amount_refused(self):
        with self.assertRaises(ValueError):
            acquire_asset_via_invoice(self.asset, supplier=self.supplier, amount="غير صحيح", user=self.user)
        invoice = acquire_asset_via_invoice(self.asset, supplier=self.supplier, amount="50000", user=self.user)
        self.assertEqual(invoice.total, Decimal("50000"))

    def test_cross_company_supplier_refused(self):
        other = create_company_with_setup(name="شركة أخرى")
        foreign = create_supplier_with_opening(company=other, name="مورّد غريب", opening_balance=0)
        with self.assertRaises(ValueError):
            acquire_asset_via_invoice(self.asset, supplier=foreign, amount="1000", user=self.user)
        self.assertEqual(PurchaseInvoice.objects.filter(asset=self.asset).count(), 0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=foreign,
            number="PI-X",
            invoice_date=datetime.date.today(),
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
            asset=self.asset,
        )
        with self.assertRaises(ValueError):
            post_purchase_invoice(invoice, user=self.user)
