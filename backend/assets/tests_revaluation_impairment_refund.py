"""إعادة تقييم بعد انخفاض: الزيادة ترد الانخفاض المحمّل على قائمة
الدخل أولًا (في حدود ما اتحمّل فعلًا)، والباقي إلى الاحتياطي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetAdjustment, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_impairment,
    record_revaluation,
    resolve_asset_accounts,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

Y = 2026


class RevaluationImpairmentRefundTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, Y)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(Y, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(Y, 1, 1),
            depreciation_start_date=datetime.date(Y, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        self.asset = Asset.objects.get(pk=asset.pk)

    def _impair(self, amount, day):
        return record_impairment(self.asset, Decimal(amount), datetime.date(Y, 3, day), user=self.user)

    def _revalue(self, nbv, day):
        return record_revaluation(self.asset, Decimal(nbv), datetime.date(Y, 6, day), user=self.user)

    def test_increase_refunds_prior_impairment_then_surplus(self):
        self._impair("20000", 10)  # القيمة الدفترية 100,000
        adj = self._revalue("130000", 10)  # زيادة 30,000
        self.assertEqual(adj.amount, Decimal("30000"))
        self.assertEqual(adj.to_expense, Decimal("20000"))
        self.assertEqual(adj.to_surplus, Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-10000"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("0"))

    def test_increase_below_prior_impairment_all_to_income_statement(self):
        self._impair("20000", 10)
        adj = self._revalue("110000", 10)  # زيادة 10,000 فقط
        self.assertEqual(adj.to_expense, Decimal("10000"))
        self.assertEqual(adj.to_surplus, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("0"))
        # بقي من الانخفاض 10,000 محمّلة على قائمة الدخل
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("10000"))

    def test_increase_without_prior_impairment_all_to_surplus(self):
        adj = self._revalue("130000", 10)  # القيمة الدفترية 120,000
        self.assertEqual(adj.amount, Decimal("10000"))
        self.assertEqual(adj.to_expense, Decimal("0"))
        self.assertEqual(adj.to_surplus, Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-10000"))

    def test_impairment_balance_is_zero_after_full_refund(self):
        self._impair("20000", 10)
        self._revalue("120000", 10)  # رد الانخفاض بالكامل
        remaining = (
            (
                AssetAdjustment.objects.filter(asset=self.asset, kind=AssetAdjustment.Kind.IMPAIRMENT).aggregate(
                    total=__import__("django").db.models.Sum("amount")
                )["total"]
            )
            - AssetAdjustment.objects.filter(asset=self.asset, kind=AssetAdjustment.Kind.REVALUATION).aggregate(
                total=__import__("django").db.models.Sum("to_expense")
            )["total"]
        )
        self.assertEqual(remaining, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("0"))
        # زيادة لاحقة كلها للاحتياطي
        adj = self._revalue("130000", 20)
        self.assertEqual(adj.to_expense, Decimal("0"))
        self.assertEqual(adj.to_surplus, Decimal("10000"))


class ImpairmentReversalLowersRefundableTests(RevaluationImpairmentRefundTests):
    """عكس اضمحلال مرحّل يخفض الرصيد القابل للرد في إعادة التقييم التالية.

    انخفاض 20,000 ثم عكس 10,000 → المتبقي المحمّل على قائمة الدخل
    10,000، فزيادة لاحقة ترد 10,000 لا 20,000.
    """

    def test_reversal_reduces_the_refundable_balance(self):
        from assets.services import create_impairment_reversal, post_impairment_reversal

        self._impair("20000", 10)
        # العكس المطلوب 10,000 بالضبط: القيمة القابلة للاسترداد = القيمة
        # الدفترية قبل العكس + 10,000 (تُقرأ من مسودة أولى ثم تُحذف).
        probe = create_impairment_reversal(self.asset, Decimal("110000"), datetime.date(Y, 4, 10), user=self.user)
        carrying_before = probe.carrying_amount_before
        probe.delete()
        reversal = create_impairment_reversal(
            self.asset, carrying_before + Decimal("10000"), datetime.date(Y, 4, 10), user=self.user
        )
        post_impairment_reversal(reversal, user=self.user)
        self.assertEqual(reversal.reversal_amount, Decimal("10000"))
        # زيادة 30,000 بعد العكس: 10,000 فقط ترد خسارة سبق تحميلها،
        # والباقي 20,000 إلى احتياطي إعادة التقييم.
        adj = self._revalue(str(carrying_before + Decimal("40000")), 10)
        self.assertEqual(adj.amount, Decimal("30000"))
        self.assertEqual(adj.to_expense, Decimal("10000"))
        self.assertEqual(adj.to_surplus, Decimal("20000"))
