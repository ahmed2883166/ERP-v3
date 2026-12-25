"""فاتورة تحسين مرسملة حدث مستقل في الإهلاك التاريخي (fixes14).

أصل 100,000 من 1 يناير، عمر 60 شهرًا (قسط 1,666.67)، فاتورة
تحسين 20,000 ترفع التكلفة إلى 120,000: قبل قسط الشهر، وفي تاريخ
القسط نفسه، وبعد القسط — لا يدخل التحسين في فترات قبل تاريخه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from partners.models import Supplier
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice


class CapitalizationEventTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        # مفيش حساب افتراضي في الكود: الفئة تربط حساباتها الخمسة هنا.
        for field, code in (
            ("asset_account", "1400"),
            ("accumulated_depreciation_account", "1410"),
            ("depreciation_expense_account", "6400"),
            ("disposal_gain_account", "4210"),
            ("disposal_loss_account", "6401"),
        ):
            setattr(self.category, field, get_account(self.company, code))
        self.category.save()
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")
        self.counter = 0

    def _asset_with_improvement(self, improvement_date):
        self.counter += 1
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة تحسين",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("0"),
            base_cost=Decimal("0"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            **accounts,
        )
        for number, day, total in (
            (f"CAP-{self.counter}-A", datetime.date(2026, 1, 1), "100000"),
            (f"CAP-{self.counter}-B", improvement_date, "20000"),
        ):
            invoice = PurchaseInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                number=number,
                invoice_date=day,
                asset=asset,
                total=Decimal(total),
            )
            post_purchase_invoice(invoice, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("120000"))
        return asset

    def _charge(self, asset, period_date):
        return AssetDepreciation.objects.get(asset=asset, period_date=period_date).amount

    def test_improvement_before_month_installment_splits_month(self):
        asset = self._asset_with_improvement(datetime.date(2026, 1, 15))
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        january = self._charge(asset, datetime.date(2026, 1, 31))
        # لا قسط 100,000 كامل (1,666.67) ولا قسط 120,000 كامل
        # (2,000): الشهر مقسوم عند تاريخ الفاتورة.
        self.assertGreater(january, Decimal("1666.67"))
        self.assertLess(january, Decimal("2000"))

    def test_improvement_on_installment_date_not_in_that_installment(self):
        asset = self._asset_with_improvement(datetime.date(2026, 1, 31))
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        self.assertEqual(self._charge(asset, datetime.date(2026, 1, 31)), Decimal("1666.67"))
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        self.assertGreater(self._charge(asset, datetime.date(2026, 2, 28)), Decimal("2000"))

    def test_improvement_after_installment_recalculates_later_only(self):
        # قسطا يناير وفبراير مرحّلان أولًا، ثم فاتورة تحسين مؤرخة
        # 15 فبراير: يناير لا يتغير وفبراير يُعاد حسابه مقسومًا.
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة تحسين لاحق",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("0"),
            base_cost=Decimal("0"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            **accounts,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="CAP-LATE-A",
            invoice_date=datetime.date(2026, 1, 1),
            asset=asset,
            total=Decimal("100000"),
        )
        post_purchase_invoice(invoice, user=self.user)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        self.assertEqual(self._charge(asset, datetime.date(2026, 2, 28)), Decimal("1666.67"))

        improvement = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="CAP-LATE-B",
            invoice_date=datetime.date(2026, 2, 15),
            asset=asset,
            total=Decimal("20000"),
        )
        post_purchase_invoice(improvement, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("120000"))
        self.assertEqual(self._charge(asset, datetime.date(2026, 1, 31)), Decimal("1666.67"))
        february = self._charge(asset, datetime.date(2026, 2, 28))
        self.assertGreater(february, Decimal("1666.67"))
        self.assertLess(february, Decimal("2100"))
