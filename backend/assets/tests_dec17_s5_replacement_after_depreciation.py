"""بندا ٥/٥ و٥/٦ — استبدال مكوّن بعد إهلاك الشهر، ويوم الاستبدال المزدوج.

٥/٥: بعد ترحيل إهلاك الشهر، استبدال مكوّن بتاريخ داخل الشهر نفسه كان يفشل
برسالة «توجد أقساط إهلاك بتاريخ لاحق» بينما الاستبعاد ينجح — لأن الاستبعاد
يعكس أقساط ما بعد التاريخ أولًا ثم يحتسب الجزئي، والاستبدال لم يكن يفعل.

٥/٦: المكوّن الجديد كان يبدأ إهلاكه في يوم الاستبدال نفسه، والقديم يُهلَك
حتى هذا اليوم شاملًا، فيُهلَك اليوم مرتين (فرق يوم كامل من قسط المكوّن).
"""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetCategory, AssetComponent, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    replace_component,
    resolve_asset_accounts,
    run_monthly_depreciation,
)
from assets.tests import AssetsTestBase
from partners.models import Supplier

REPLACEMENT_DAY = datetime.date(2027, 2, 15)


class ReplacementAfterMonthlyDepreciationTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("100000"),
            base_cost=Decimal("0"),
            useful_life_months=12,
            **resolve_asset_accounts(self.company, category),
        )
        self.eng = AssetComponent.objects.create(
            asset=self.asset, code="ENG", name_ar="محرك", original_cost=Decimal("60000"), useful_life_months=12
        )
        AssetComponent.objects.create(
            asset=self.asset, code="BDY", name_ar="هيكل", original_cost=Decimal("40000"), useful_life_months=12
        )
        self._fund(self.cash)
        acquire_asset_cash(self.asset, treasury_account_id=self.cash.id, user=self.user)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد")

    def _replace(self, new_cost="70000"):
        return replace_component(
            self.asset,
            self.eng,
            replacement_date=REPLACEMENT_DAY,
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost=new_cost,
            new_life_months=12,
            purchase_source="CASH",
            treasury_account_id=self.cash.id,
            user=self.user,
        )

    def test_replacement_after_the_month_depreciation_is_posted_succeeds(self):
        """بعد إهلاك فبراير: الاستبدال بتاريخ داخله ينجح مثل الاستبعاد."""
        run_monthly_depreciation(self.company, 2027, 1, user=self.user)
        run_monthly_depreciation(self.company, 2027, 2, user=self.user)
        replacement = self._replace()
        self.assertEqual(replacement.replacement_date, REPLACEMENT_DAY)
        self.eng.refresh_from_db()
        self.assertEqual(self.eng.status, AssetComponent.Status.REPLACED)
        # الأيام بعد الاستبدال في فبراير عُكست ثم أُعيد احتساب المستحق حتى التاريخ.
        later = AssetDepreciation.objects.filter(
            asset=self.asset,
            component=self.eng,
            period_date__gt=REPLACEMENT_DAY,
            journal_entry__status="POSTED",
        )
        self.assertFalse(later.exists())

    def test_replacement_day_is_not_depreciated_twice(self):
        replacement = self._replace()
        replacement.new_component.refresh_from_db()
        # المكوّن الجديد يبدأ من اليوم التالي: القديم أخذ يوم الاستبدال.
        self.assertEqual(
            replacement.new_component.depreciation_start_date, REPLACEMENT_DAY + datetime.timedelta(days=1)
        )
