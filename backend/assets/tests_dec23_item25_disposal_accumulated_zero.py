"""بند ٢٥ — مجمع الإهلاك لا يتصفر بعد استبعاد كل الأصول (٢٣ ديسمبر).

التقرير: بعد استبعاد الأصول الثلاثة صار 1400 = 0 و1410 = −1,256.19،
ومطابقة السجل تقول سجل 0 مقابل دفتر 1,256.19 — بقية مجمع إهلاك بلا أصول.

السبب: قيد الاستبعاد كان يقصّ المجمع عند (التكلفة − التخريدية)، فأي مجمع
مسجَّل فوق ذلك يبقى على 1410 بلا وحدة تحمله. الاختبارات هنا تُثبت أن القيد
يقفل المجمع المسجَّل كاملًا، وأن الزائد يُردّ لمصروف الإهلاك (إهلاك سابق
أكثر من اللازم) لا إلى ربح بيع، وأن القيد يبقى متوازنًا.
"""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetDepreciation
from assets.services import dispose_asset
from assets.tests import AssetsTestBase


class DisposalAccumulatedZeroTests(AssetsTestBase):
    def _ready_asset(self, cost="120000", life=2):
        data = self._create_asset(cost=cost, life=life)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return Asset.objects.get(pk=data["id"])

    def _post_extra_installment(self, asset, amount):
        """قسط إهلاك مرحّل زائد عن العمر — حالة دفتر الشركة التي رصدها التقرير."""
        from accounting.services import post_journal

        entry = post_journal(
            company=asset.company,
            entry_date=datetime.date(2027, 2, 28),
            description="قسط إهلاك مرحّل سابقًا (بيانات الشركة)",
            lines=[
                {"account": asset.depreciation_expense_account, "debit": amount, "credit": Decimal("0")},
                {"account": asset.accumulated_depreciation_account, "debit": Decimal("0"), "credit": amount},
            ],
            source_type="asset_depreciation",
            source_id=str(asset.pk),
            created_by=self.user,
            branch=asset.branch,
        )
        AssetDepreciation.objects.create(
            asset=asset,
            component=None,
            period_date=datetime.date(2027, 2, 28),
            amount=amount,
            is_partial=True,
            journal_entry=entry,
        )

    def test_disposal_closes_recorded_accumulated_and_balances(self):
        """الحالة السليمة: المجمع المسجَّل كله يُقفل والقيد متوازن."""
        asset = self._ready_asset()
        self._run(year=2027, month=1)
        asset.refresh_from_db()
        accumulated_before = asset.accumulated_depreciation
        self.assertEqual(accumulated_before, Decimal("60000.00"))
        # استبعاد في شهر القسط نفسه: الجزئي المستحق حتى 31 يناير صفر
        disposal = dispose_asset(asset, datetime.date(2027, 1, 31), Decimal("0"), user=self.user)
        self.assertEqual(disposal.accumulated_depreciation, accumulated_before)
        lines = list(disposal.journal_entry.lines.all())
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")), sum((line.credit for line in lines), Decimal("0"))
        )

    def test_over_depreciated_asset_leaves_no_residual_on_accumulated(self):
        """قبل الإصلاح: 1410 يبقى 1,256.19 بعد استبعاد الأصل الأخير."""
        asset = self._ready_asset()
        self._run(year=2027, month=1)
        self._run(year=2027, month=2)
        asset.refresh_from_db()
        self._post_extra_installment(asset, Decimal("1256.19"))
        asset.refresh_from_db()
        accumulated_before = asset.accumulated_depreciation
        self.assertEqual(accumulated_before, Decimal("121256.19"))
        # الحالة التي رصدها التقرير: مجمع يزيد عن (التكلفة − التخريدية) بـ1,256.19
        self.assertEqual(accumulated_before - asset.depreciable_amount, Decimal("1256.19"))

        disposal = dispose_asset(asset, datetime.date(2027, 3, 1), Decimal("0"), user=self.user)
        # بعد الإصلاح: المجمع المسجَّل كله في القيد — لا رصيد معلق على 1410
        self.assertEqual(disposal.accumulated_depreciation, accumulated_before)
        self.assertEqual(disposal.net_book_value, Decimal("0"))
        self.assertEqual(disposal.gain, Decimal("0"))
        self.assertEqual(disposal.loss, Decimal("0"))
        lines = list(disposal.journal_entry.lines.all())
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")), sum((line.credit for line in lines), Decimal("0"))
        )
        # الزائد ردّ لمصروف الإهلاك نفسه لا إلى ربح بيع
        expense_account_id = asset.depreciation_expense_account.pk
        excess_credit = sum(
            (line.credit for line in lines if line.account_id == expense_account_id),
            Decimal("0"),
        )
        self.assertEqual(excess_credit, Decimal("1256.19"))
        # لا سطر ربح بيع: متحصلات صفر وقيمة دفترية صفر
        self.assertFalse(
            [
                line
                for line in lines
                if line.credit > 0
                and line.account_id != asset.asset_account_id
                and line.account_id != expense_account_id
            ]
        )
