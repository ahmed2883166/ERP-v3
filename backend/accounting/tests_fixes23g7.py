"""موانع إقفال: تسويات/جرد/NRV/استلام/عكس اضمحلال مسودة داخل السنة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import get_account
from accounting.tests import make_company
from assets.models import Asset, AssetCategory, AssetImpairmentReversal
from assets.services import resolve_asset_accounts, seed_asset_categories
from core.services import create_fiscal_year
from partners.models import Supplier
from purchasing.models import GoodsReceiptNote, PurchaseOrder
from retail.models import (
    InventoryValuationAssessment,
    Product,
    StockAdjustment,
    StockCountSession,
)


class ClosingBlockersG7Tests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.fy = create_fiscal_year(self.company, 2024)
        self.day = datetime.date(2024, 6, 15)

    def _kinds(self):
        return {b["kind"]: b for b in pre_close_check(self.company, self.fy)}

    def test_draft_stock_adjustment_blocks(self):
        StockAdjustment.objects.create(
            company=self.company, branch=self.branch, number="ADJ-1", adjustment_date=self.day
        )
        blocker = self._kinds()["stock_adjustments"]
        self.assertEqual(blocker["items"][0]["label"], "ADJ-1")
        self.assertIn(self.branch.name, blocker["items"][0]["detail"])

    def test_count_session_counting_and_review_block(self):
        for number, status in (("CNT-1", "COUNTING"), ("CNT-2", "REVIEW")):
            StockCountSession.objects.create(
                company=self.company,
                branch=self.branch,
                number=number,
                count_date=self.day,
                status=status,
            )
        self.assertEqual(self._kinds()["stock_count_sessions"]["count"], 2)

    def test_draft_nrv_blocks_with_write_down(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف NRV",
            sku="NRV-G7",
            purchase_price=Decimal("500"),
            sale_price=Decimal("600"),
        )
        InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            number="NRV-1",
            assessment_date=self.day,
            nrv_per_unit=Decimal("430"),
            book_value_before=Decimal("500000"),
            book_value_after=Decimal("430000"),
            adjustment_amount=Decimal("70000"),
        )
        item = self._kinds()["nrv_assessments"]["items"][0]
        self.assertEqual(item["label"], "NRV-1")
        self.assertIn("صنف NRV", item["detail"])
        self.assertIn("70000", item["detail"])

    def test_draft_grn_blocks(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد G7")
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PO-G7",
            order_date=self.day,
        )
        GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_order=order,
            number="GRN-G7",
            receipt_date=self.day,
        )
        item = self._kinds()["goods_receipts"]["items"][0]
        self.assertEqual(item["label"], "GRN-G7")
        self.assertIn("مورّد G7", item["detail"])

    def test_draft_impairment_reversal_blocks(self):
        seed_asset_categories(self.company)
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        # الوراثة من الجذر (١٩ ديسمبر): تسجيل أصل يرفض فئة بلا حسابات، فتُربط هنا.
        category.asset_account = get_account(self.company, "1400")
        category.accumulated_depreciation_account = get_account(self.company, "1410")
        category.depreciation_expense_account = get_account(self.company, "6400")
        category.disposal_gain_account = get_account(self.company, "4210")
        category.disposal_loss_account = get_account(self.company, "6401")
        category.save()
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code="AST-G7",
            name_ar="معدة G7",
            acquisition_date=datetime.date(2024, 1, 1),
            depreciation_start_date=datetime.date(2024, 1, 1),
            original_cost=Decimal("100000"),
            useful_life_months=60,
            **resolve_asset_accounts(self.company, category=category),
        )
        AssetImpairmentReversal.objects.create(
            asset=asset,
            event_date=self.day,
            recoverable_value=Decimal("80000"),
            hypothetical_book_value=Decimal("90000"),
            carrying_amount_before=Decimal("70000"),
            reversal_amount=Decimal("10000"),
        )
        item = self._kinds()["asset_impairment_reversals"]["items"][0]
        self.assertEqual(item["label"], "AST-G7")
        self.assertIn("10000", item["detail"])

    def test_outside_year_and_posted_do_not_block(self):
        StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number="ADJ-OLD",
            adjustment_date=datetime.date(2023, 6, 15),
        )
        StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            number="ADJ-POSTED",
            adjustment_date=self.day,
            status=StockAdjustment.Status.POSTED,
        )
        self.assertNotIn("stock_adjustments", self._kinds())
