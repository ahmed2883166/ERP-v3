"""fixes19: عكس تعديل إعادة تقييم/اضمحلال بمستند عكس مرحّل (M-011).

التعديل كان نهائيًا: لا سبيل لعكس إعادة تقييم خاطئة أو اضمحلال سُجّل بالخطأ
إلا بقيد يدوي خارج المستندات. `reverse_asset_adjustment` ينشئ مستند عكس
بسبب مكتوب وقيد عكسي مربوط، ويعيد الأرصدة كما كانت قبل التعديل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from assets.models import Asset, AssetAdjustment, AssetAdjustmentReversal, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_impairment,
    record_revaluation,
    resolve_asset_accounts,
    reverse_adjustment_reversal,
    reverse_asset_adjustment,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class AdjustmentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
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
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.asset = self._asset()
        self.today = datetime.date(2026, 6, 1)

    def _asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة عكس تعديل",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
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
        return Asset.objects.get(pk=asset.pk)

    def _asset_gl(self):
        return gl_balance(self.company, self.asset.asset_account.code)

    def test_reverse_revaluation_restores_asset_balance(self):
        before = self._asset_gl()
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        after = self._asset_gl()
        self.assertEqual(after - before, Decimal("30000.00"))

        reversal = reverse_asset_adjustment(adjustment, user=self.user, reason="إعادة تقييم خاطئة")
        self.assertEqual(reversal.amount, adjustment.amount)
        self.assertEqual(reversal.status, AssetAdjustmentReversal.Status.POSTED)
        self.assertIsNotNone(reversal.journal_entry_id)
        self.assertEqual(self._asset_gl(), before)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.journal_entry.status, "REVERSED")

    def test_reverse_impairment_restores_accumulated_depreciation(self):
        # الاضمحلال يخفض القيمة الدفترية عبر **مجمع الإهلاك** لا حساب الأصل.
        code = self.asset.accumulated_depreciation_account.code
        before = gl_balance(self.company, code)
        adjustment = record_impairment(self.asset, Decimal("20000"), self.today, user=self.user)
        self.assertEqual(gl_balance(self.company, code) - before, Decimal("-20000.00"))

        reverse_asset_adjustment(adjustment, user=self.user, reason="اضمحلال مسجّل بالخطأ")
        self.assertEqual(gl_balance(self.company, code), before)

    def test_double_reversal_is_refused(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        reverse_asset_adjustment(adjustment, user=self.user, reason="خطأ")
        with self.assertRaisesMessage(ValueError, "معكوس بالفعل"):
            reverse_asset_adjustment(adjustment, user=self.user, reason="مرة تانية")

    def test_reason_is_mandatory(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        before = self._asset_gl()
        with self.assertRaisesMessage(ValueError, "سبب عكس التعديل مطلوب"):
            reverse_asset_adjustment(adjustment, user=self.user, reason="  ")
        self.assertEqual(self._asset_gl(), before)
        self.assertFalse(AssetAdjustmentReversal.objects.filter(adjustment=adjustment).exists())

    def test_reversal_date_cannot_precede_the_adjustment(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ التعديل"):
            reverse_asset_adjustment(
                adjustment,
                user=self.user,
                reason="خطأ",
                event_date=datetime.date(2026, 1, 15),
            )

    def test_undoing_the_reversal_brings_the_adjustment_effect_back(self):
        before = self._asset_gl()
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        after_adjustment = self._asset_gl()
        reversal = reverse_asset_adjustment(adjustment, user=self.user, reason="خطأ")
        self.assertEqual(self._asset_gl(), before)

        reverse_adjustment_reversal(reversal, user=self.user, reason="العكس نفسه خطأ")
        reversal.refresh_from_db()
        self.assertEqual(reversal.status, AssetAdjustmentReversal.Status.REVERSED)
        self.assertEqual(self._asset_gl(), after_adjustment)
        self.assertIsNotNone(reversal.reversal_journal_id)

    def test_endpoint_requires_reason_and_creates_the_document(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/assets/adjustments/{adjustment.pk}/reverse/"
        missing = client.post(url, {}, format="json")
        self.assertEqual(missing.status_code, 400, missing.content)
        ok = client.post(url, {"reason": "إعادة تقييم خاطئة"}, format="json")
        self.assertEqual(ok.status_code, 201, ok.content)
        # الرد مستند العكس نفسه لا الحمولة: المبلغ والقيد والحالة.
        self.assertEqual(Decimal(str(ok.data["amount"])), adjustment.amount)
        self.assertEqual(ok.data["status"], "POSTED")
        self.assertIsNotNone(ok.data["journal_entry_number"])
        self.assertEqual(ok.data["kind"], adjustment.kind)
        self.assertEqual(AssetAdjustmentReversal.objects.filter(adjustment=adjustment).count(), 1)
        self.assertTrue(AssetAdjustment.objects.filter(pk=adjustment.pk).exists())

    def test_disposed_asset_adjustment_cannot_be_reversed(self):
        """أصل مستبعد: تعديله لا يُعكس — الاستبعاد أقفل الدفاتر."""
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        Asset.objects.filter(pk=self.asset.pk).update(status=Asset.Status.DISPOSED)
        with self.assertRaisesMessage(ValueError, "قبل معالجة حالة الأصل"):
            reverse_asset_adjustment(adjustment, user=self.user, reason="خطأ")
        self.assertFalse(AssetAdjustmentReversal.objects.filter(adjustment=adjustment).exists())
