"""بند ٥/٨ — يوم الاضمحلال/إعادة التقييم يُهلَك بالمعدل القديم.

تعديل القيمة كان «يسري بعد يومه»: مقطع الإهلاك يشمل يوم الحدث بالمعدل
القديم، والمعدل الجديد يبدأ من الغد. الصحيح أن الحدث يسري من يومه (مثل
تغيير التقدير): الأيام قبله بالمعدل القديم، ويومه وما بعده بالمعدل الجديد
المشتق من القيمة الدفترية الجديدة.
"""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetAdjustment, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    post_partial_depreciation,
    record_impairment,
    resolve_asset_accounts,
)
from assets.tests import AssetsTestBase

EVENT_DAY = datetime.date(2027, 1, 16)


class AdjustmentDayRateTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة اضمحلال",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            **resolve_asset_accounts(self.company, category),
        )
        self._fund(self.cash)
        acquire_asset_cash(self.asset, treasury_account_id=self.cash.id, user=self.user)
        self.asset.refresh_from_db()

    def test_event_day_is_charged_at_the_new_rate(self):
        # قسط يناير الكامل 10,000 على 31 يومًا = 322.58/يوم.
        old_daily = Decimal("10000") / Decimal("31")
        record_impairment(self.asset, amount=Decimal("60000"), event_date=EVENT_DAY, user=self.user)
        self.asset.refresh_from_db()
        _entry, total = post_partial_depreciation(self.asset, EVENT_DAY, user=self.user)
        sixteen_old_days = (old_daily * 16).quantize(Decimal("0.01"))
        # بالمعدل القديم كان 16 يومًا كاملة؛ بالجديد 15 يومًا قديمة + يوم
        # واحد بالمعدل المخفَّض بعد الاضمحلال.
        self.assertLess(total, sixteen_old_days)
        self.assertGreater(total, (old_daily * 15).quantize(Decimal("0.01")))
        self.assertTrue(AssetAdjustment.objects.filter(asset=self.asset, kind="IMPAIRMENT").exists())
