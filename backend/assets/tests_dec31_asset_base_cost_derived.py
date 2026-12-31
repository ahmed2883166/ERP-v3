"""٣١ ديسمبر — أصل يُنشأ برمجيًا بلا `base_cost` يستهلك بدل ما يُتخطّى بصمت.

المسلسل كان المسار الوحيد الذي يحسب `base_cost = original_cost − المكونات`،
فأصل يُنشأ من ORM أو استيراد أو سكربت يبقى `base_cost = صفر`، و`units()`
لا تولّد له وحدة أساسية، فيرجع تشغيل الإهلاك «لا قسط مستحق» شهرًا بعد شهر
بلا خطأ ولا تنبيه. الاشتقاق الآن في `Asset.save()` مرة واحدة لكل مسارات
الإنشاء، وهذا الملف يثبته ويثبت أنه لا يمسّ الأصل الموزّع على مكونات.
"""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetComponent, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    sync_asset_cost,
)

from .tests import AssetsTestBase, gl_balance


class DerivedBaseCostTests(AssetsTestBase):
    def _orm_asset(self, *, cost="120000", base=None, code=None, life=12):
        """أصل يُنشأ مباشرة بلا مسلسل — استيراد/سكربت/ORM.

        `base=None` تعني «لم يُمرَّر الحقل» — وهي حالة الخلل: المنشئ أعطى
        التكلفة الإجمالية وحدها.
        """
        category = self._category()
        fields = dict(
            company=self.company,
            branch=self.branch,
            category=category,
            code=code or next_asset_code(self.company),
            name_ar="معدة استيراد",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal(cost),
            salvage_value=Decimal("0"),
            useful_life_months=life,
            **resolve_asset_accounts(self.company, category),
        )
        if base is not None:
            fields["base_cost"] = Decimal(base)
        return Asset.objects.create(**fields)

    def test_asset_created_without_base_cost_depreciates(self):
        self._fund(self.cash)
        asset = self._orm_asset()
        acquire_asset_cash(asset, treasury_account_id=self.cash.id, user=self.user)

        result = run_monthly_depreciation(self.company, 2027, 1, user=self.user)

        self.assertEqual(result["skipped"], [], "الأصل اشتق جزأه الأساسي فلازم يستهلك")
        self.assertEqual(result["assets_posted"], 1)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("10000"))
        asset.refresh_from_db()
        self.assertEqual(asset.base_cost, Decimal("120000"))
        row = AssetDepreciation.objects.get(asset=asset)
        self.assertEqual(row.amount, Decimal("10000"))
        self.assertEqual(str(row.period_date), "2027-01-31")
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-10000"))

    def test_second_month_after_derivation_keeps_accumulating(self):
        self._fund(self.cash)
        asset = self._orm_asset()
        acquire_asset_cash(asset, treasury_account_id=self.cash.id, user=self.user)

        run_monthly_depreciation(self.company, 2027, 1, user=self.user)
        run_monthly_depreciation(self.company, 2027, 2, user=self.user)

        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("20000"))
        self.assertEqual(asset.net_book_value, Decimal("100000"))

    def test_explicit_zero_base_cost_on_a_component_split_asset_is_kept(self):
        # أصل تكلفته كلها على مكوناته: المنشئ يمرّر صفرًا صراحةً، فلا
        # اشتقاق — وإلا صار الجزء الأساسي = التكلفة كلها وتضاعفت.
        asset = self._orm_asset(base="0")
        AssetComponent.objects.create(
            asset=asset,
            code="ENG",
            name_ar="محرك",
            original_cost=Decimal("60000"),
            useful_life_months=12,
        )
        AssetComponent.objects.create(
            asset=asset,
            code="BDY",
            name_ar="هيكل",
            original_cost=Decimal("60000"),
            useful_life_months=12,
        )
        sync_asset_cost(asset)

        asset.refresh_from_db()
        self.assertEqual(asset.base_cost, Decimal("0"))
        self.assertEqual(asset.original_cost, Decimal("120000"))
        self.assertEqual([unit[0] is None for unit in asset.units()], [False, False])
        asset.check_cost_consistent()

    def test_base_cost_stays_consistent_when_a_component_is_added_later(self):
        asset = self._orm_asset()
        AssetComponent.objects.create(
            asset=asset,
            code="ENG",
            name_ar="محرك",
            original_cost=Decimal("5000"),
            useful_life_months=12,
        )
        sync_asset_cost(asset)

        asset.refresh_from_db()
        self.assertEqual(asset.base_cost, Decimal("120000"))
        self.assertEqual(asset.original_cost, Decimal("125000"))
        asset.check_cost_consistent()

    def test_update_does_not_re_derive_base_cost(self):
        asset = self._orm_asset()
        asset.useful_life_months = 24
        asset.save()

        asset.refresh_from_db()
        self.assertEqual(asset.base_cost, Decimal("120000"))
        self.assertEqual(asset.original_cost, Decimal("120000"))

    def test_asset_without_cost_keeps_zero_base_cost(self):
        # أصل بلا تكلفة (يُبنى على مكونات لاحقًا): لا شيء يُشتق.
        asset = self._orm_asset(cost="0")

        self.assertEqual(asset.base_cost, Decimal("0"))
