"""٣١ ديسمبر — أصل بتكلفة بلا أساس إهلاك يظهر بتنبيه بدل ما يُستهلك بصمت.

محرك الإهلاك يبني وحداته من `base_cost` + المكونات النشطة، فأصل أُنشئ
برمجيًا بتكلفة وبلا `base_cost` ولا مكونات كان يبقى بلا قسط ولا رسالة.
الحارس هنا ليس حسابًا تلقائيًا في النموذج (كان يفسد حالة الأصل المقسّم على
مكونات)، بل تنبيه ظاهر في السجل وعلى مسلسل الأصل، مع بقاء الحساب في
مسارات الإنشاء التي تعرف نيّتها (المسلسل يحسبه، والبذر يمرّره).
"""

from decimal import Decimal

from assets.models import Asset, AssetComponent
from assets.serializers import AssetSerializer
from assets.services import register_report, resolve_asset_accounts

from .tests import AssetsTestBase

WARNING = "أصل بلا أساس تكلفة — الإهلاك لن يُحسب"


class BaseCostWarningTests(AssetsTestBase):
    def _plain_asset(self, *, cost="10000", base="10000", code="AST-W1"):
        """أصل يُنشأ مباشرة بلا مسلسل — يحاكي استيرادًا أو سكربتًا."""
        return Asset.objects.create(
            **resolve_asset_accounts(self.company, self._category()),
            company=self.company,
            branch=self.branch,
            category=self._category(),
            code=code,
            name_ar="أصل اختبار",
            acquisition_date="2026-01-01",
            depreciation_start_date="2026-01-01",
            original_cost=Decimal(cost),
            base_cost=Decimal(base),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method=Asset.Method.STRAIGHT_LINE,
            created_by=self.user,
        )

    def test_asset_with_cost_and_no_base_and_no_components_is_flagged(self):
        asset = self._plain_asset(base="0")

        self.assertEqual(asset.base_cost_warning, WARNING)
        report = register_report(self.company)
        row = next(r for r in report["rows"] if r["id"] == asset.pk)
        self.assertEqual(row["base_cost_warning"], WARNING)
        self.assertEqual(
            [w["asset_id"] for w in report["warnings"]],
            [asset.pk],
            "التنبيه لازم يظهر في قائمة تحذيرات السجل مش في الصف بس",
        )
        self.assertEqual(report["warnings"][0]["code"], asset.code)

    def test_asset_split_on_components_is_not_flagged(self):
        asset = self._plain_asset(base="0")
        AssetComponent.objects.create(
            asset=asset,
            code="C1",
            name_ar="مكوّن",
            original_cost=Decimal("10000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
        )

        self.assertIsNone(asset.base_cost_warning)
        self.assertEqual(register_report(self.company)["warnings"], [])

    def test_asset_with_base_cost_is_not_flagged(self):
        asset = self._plain_asset(base="10000")

        self.assertIsNone(asset.base_cost_warning)
        self.assertEqual(register_report(self.company)["warnings"], [])

    def test_serializer_exposes_the_warning(self):
        asset = self._plain_asset(base="0")

        self.assertEqual(AssetSerializer(asset).data["base_cost_warning"], WARNING)

    def test_asset_created_through_the_serializer_is_not_flagged(self):
        # المسار الطبيعي (الشاشة) بيحسب base_cost بنفسه — لا تنبيه.
        data = self._create_asset(cost="120000")
        asset = Asset.objects.get(pk=data["id"])

        self.assertEqual(asset.base_cost, Decimal("120000"))
        self.assertIsNone(asset.base_cost_warning)

    def test_zero_cost_asset_is_not_flagged(self):
        asset = self._plain_asset(cost="0", base="0", code="AST-W2")

        self.assertIsNone(asset.base_cost_warning)
