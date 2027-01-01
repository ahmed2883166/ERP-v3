"""٣١ ديسمبر — تمرير `base_cost` موضعيًا لا يُشتق منه (اكتشاف التمرير).

منشئ Django يقبل قيم الحقول موضعيًا بترتيب `concrete_fields`، واكتشاف
«هل مرّر المنشئ base_cost؟» كان يفحص `kwargs` وحده: قيمة موضعية صريحة
(`base_cost=0` لأصل موزّع على مكونات) كانت تُقرأ كأنها لم تُمرَّر، فيشتق
`save()` الأساس من التكلفة الأصلية — فيصير للأصل جزء أساسي **ومكونات**،
ويتضاعف الإهلاك.
"""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetComponent
from assets.services import next_asset_code, resolve_asset_accounts

from .tests import AssetsTestBase


class PositionalBaseCostTests(AssetsTestBase):
    def _positional_clone(self, source, *, base_cost):
        """نسخة من أصل بتمرير كل الحقول **موضعيًا** بنفس ترتيب الحقول."""
        values = [getattr(source, field.attname) for field in Asset._meta.concrete_fields]
        index = next(
            position for position, field in enumerate(Asset._meta.concrete_fields) if field.name == "base_cost"
        )
        values[index] = Decimal(base_cost)
        code_index = next(
            position for position, field in enumerate(Asset._meta.concrete_fields) if field.name == "code"
        )
        values[code_index] = next_asset_code(self.company)
        return Asset(*values)

    def test_positional_zero_base_cost_is_not_derived(self):
        category = self._category()
        source = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="أصل موزّع",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            base_cost=Decimal("0"),
            **resolve_asset_accounts(self.company, category),
        )

        clone = self._positional_clone(source, base_cost="0")
        clone.save()
        clone.refresh_from_db()

        self.assertEqual(clone.base_cost, Decimal("0.0000"), "الأساس الممرَّر موضعيًا صفرًا يبقى صفرًا")
        self.assertEqual(clone.original_cost, Decimal("120000.00"))

    def test_positional_base_cost_matches_components_and_depreciates_once(self):
        category = self._category()
        source = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="أصل موزّع بمكونات",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            base_cost=Decimal("0"),
            **resolve_asset_accounts(self.company, category),
        )
        clone = self._positional_clone(source, base_cost="0")
        clone.save()
        AssetComponent.objects.create(
            asset=clone,
            code="CMP-1",
            name_ar="مكوّن أول",
            original_cost=Decimal("60000"),
            useful_life_months=12,
            depreciation_start_date=datetime.date(2027, 1, 1),
            salvage_value=Decimal("0"),
        )
        AssetComponent.objects.create(
            asset=clone,
            code="CMP-2",
            name_ar="مكوّن ثانٍ",
            original_cost=Decimal("60000"),
            useful_life_months=12,
            depreciation_start_date=datetime.date(2027, 1, 1),
            salvage_value=Decimal("0"),
        )

        clone.refresh_from_db()

        self.assertEqual(clone.base_cost, Decimal("0.0000"))
        self.assertEqual(clone.depreciable_amount, Decimal("120000.00"), "الإجمالي = المكونات وحدها")
        units = clone.units()
        self.assertEqual(sum((unit[1] for unit in units), Decimal("0")), Decimal("120000.00"), "لا إهلاك مزدوج")
