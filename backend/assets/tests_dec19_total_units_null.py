"""حقل total_units عند إنشاء أصل.

الشاشة كانت ترسل `total_units: null` لكل طريقة إهلاك غير «وحدات الإنتاج»،
والموديل null=False بقيمة افتراضية صفر، فيرفض المسلسل الطلب 400 «لا يمكن
لهذا الحقل أن يكون فارغاً null» — أي أن تسجيل أي أصل بقسط ثابت أو متناقص
كان مستحيلًا من الشاشة.

والتحقق الجديد: أصل «وحدات الإنتاج» بإجمالي وحدات صفر (أو null) يُرفض عند
الحفظ برسالة حقل واضحة، لا يُحفظ ثم يفشل أول إهلاك برسالة خدمة متأخرة.
"""

from decimal import Decimal

from assets.models import Asset
from assets.tests import ACQUISITION_DATE, AssetsTestBase


class TotalUnitsNullTests(AssetsTestBase):
    def _post(self, **extra):
        payload = {
            "branch": self.branch.id,
            "category": self._category().id,
            # الاسم مولّد من شجرة التصنيفات وصار للقراءة فقط (١٩ ديسمبر):
            # إرساله كان يردّ 400 قبل أي فحص آخر.
            "acquisition_date": str(ACQUISITION_DATE),
            "original_cost": "120000",
            "salvage_value": "0",
            "useful_life_months": 12,
        }
        payload.update(extra)
        return self.client.post(f"/api/assets/assets/?company={self.company.id}", payload, format="json")

    def _assert_nothing_saved(self, before):
        # لا أصل جديد: العدد كما كان، ولا أصل بوحدات إنتاج أُضيف.
        self.assertEqual(Asset.objects.count(), before)
        self.assertFalse(Asset.objects.filter(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION).exists())

    def test_straight_line_without_total_units_is_created(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._asset(resp.data["id"]).total_units, Decimal("0"))

    def test_straight_line_with_explicit_null_total_units_is_created(self):
        # مسار الشاشة نفسه: total_units: null مع قسط ثابت.
        resp = self._post(depreciation_method=Asset.Method.STRAIGHT_LINE, total_units=None)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._asset(resp.data["id"]).total_units, Decimal("0"))

    def test_declining_balance_with_null_total_units_is_created(self):
        resp = self._post(depreciation_method=Asset.Method.DECLINING_BALANCE, declining_rate="200", total_units=None)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._asset(resp.data["id"]).total_units, Decimal("0"))

    def test_units_of_production_with_null_total_units_is_refused(self):
        before = Asset.objects.count()
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units=None)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("total_units", resp.data)
        self.assertIn("إجمالي وحدات متوقعة أكبر من صفر", str(resp.data["total_units"]))
        self._assert_nothing_saved(before)

    def test_units_of_production_with_zero_total_units_is_refused(self):
        before = Asset.objects.count()
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("total_units", resp.data)
        self.assertIn("إجمالي وحدات متوقعة أكبر من صفر", str(resp.data["total_units"]))
        self._assert_nothing_saved(before)

    def test_units_of_production_with_units_is_created(self):
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units="10000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._asset(resp.data["id"]).total_units, Decimal("10000"))

    def test_editing_name_of_units_asset_is_not_blocked(self):
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units="10000")
        self.assertEqual(resp.status_code, 201, resp.content)
        patched = self.client.patch(
            f"/api/assets/assets/{resp.data['id']}/?company={self.company.id}",
            {"salvage_value": "750"},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.content)

    def test_editing_name_of_legacy_zero_units_asset_is_not_blocked(self):
        # أصل قديم محفوظ بإجمالي وحدات صفر (قبل التحقق) يبقى قابلًا للتعديل
        # في حقول أخرى — الحارس على الحقل نفسه فقط.
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units="10000")
        self.assertEqual(resp.status_code, 201, resp.content)
        Asset.objects.filter(pk=resp.data["id"]).update(total_units=Decimal("0"))
        patched = self.client.patch(
            f"/api/assets/assets/{resp.data['id']}/?company={self.company.id}",
            {"salvage_value": "500", "depreciation_method": Asset.Method.UNITS_OF_PRODUCTION},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.content)

    def test_legacy_units_asset_with_zero_units_is_reported_by_the_monthly_run(self):
        """أصل قديم محفوظ قبل الحارس: الإهلاك الشهري يبلّغ عنه ولا يرحّل شيئًا.

        سلوك اليوم (موثَّق هنا لأنه ما يتغيّرش بالباتش): التشغيل لا ينكسر،
        يرجّع خطأ للأصل في `errors` برسالة «طريقة وحدات الإنتاج تحتاج إجمالي
        وحدات متوقعة أكبر من صفر.» ولا ينشئ سطر إهلاك — أي أن الأصل يبقى بلا
        إهلاك حتى يُصحَّح إجمالي وحداته.
        """
        self._fund(self.cash, "500000")
        resp = self._post(depreciation_method=Asset.Method.UNITS_OF_PRODUCTION, total_units="10000")
        self.assertEqual(resp.status_code, 201, resp.content)
        asset_id = resp.data["id"]
        self._acquire_cash(asset_id)
        Asset.objects.filter(pk=asset_id).update(total_units=Decimal("0"))

        data = self._run()
        self.assertEqual(data["assets_posted"], 0)
        self.assertTrue(
            any("إجمالي وحدات" in item["error"] for item in data["errors"]),
            data["errors"],
        )
        self.assertFalse(Asset.objects.get(pk=asset_id).depreciations.exists())

    def test_switching_to_units_of_production_without_units_is_refused(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        switched = self.client.patch(
            f"/api/assets/assets/{resp.data['id']}/?company={self.company.id}",
            {"depreciation_method": Asset.Method.UNITS_OF_PRODUCTION},
            format="json",
        )
        self.assertEqual(switched.status_code, 400, switched.content)
        self.assertIn("total_units", switched.data)


class TotalUnitsModelGuardTests(AssetsTestBase):
    """حارس الموديل: أي مسار برمجي غير المسلسل (استيراد/سكربت) لا يحفظ أصلًا بلا وحدات."""

    def _asset_object(self, method, total_units):
        from assets.models import Asset as AssetModel
        from assets.services import resolve_asset_accounts

        accounts = resolve_asset_accounts(self.company, category=self._category())
        return AssetModel(
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
            company=self.company,
            branch=self.branch,
            category=self._category(),
            code="AST-TEST-1",
            name_ar="أصل اختبار",
            acquisition_date=ACQUISITION_DATE,
            depreciation_start_date=ACQUISITION_DATE,
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            depreciation_method=method,
            total_units=total_units,
        )

    def test_model_full_clean_refuses_units_of_production_with_zero_units(self):
        from django.core.exceptions import ValidationError

        asset = self._asset_object(Asset.Method.UNITS_OF_PRODUCTION, Decimal("0"))
        with self.assertRaises(ValidationError) as caught:
            asset.full_clean()
        self.assertIn("total_units", caught.exception.message_dict)

    def test_model_full_clean_accepts_units_of_production_with_units(self):
        asset = self._asset_object(Asset.Method.UNITS_OF_PRODUCTION, Decimal("10000"))
        asset.full_clean()

    def test_model_full_clean_does_not_require_units_for_straight_line(self):
        asset = self._asset_object(Asset.Method.STRAIGHT_LINE, Decimal("0"))
        asset.full_clean()


class AssetNameEditingTests(AssetsTestBase):
    def test_generated_name_can_be_edited_and_survives_until_category_changes(self):
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category().id,
                "acquisition_date": str(ACQUISITION_DATE),
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        asset_id = resp.data["id"]
        generated = Asset.objects.get(pk=asset_id).name_ar
        self.assertTrue(generated)

        renamed = self.client.patch(
            f"/api/assets/assets/{asset_id}/?company={self.company.id}",
            {"name_ar": "ماكينة تغليف الخط الثاني"},
            format="json",
        )
        self.assertEqual(renamed.status_code, 200, renamed.content)
        self.assertEqual(Asset.objects.get(pk=asset_id).name_ar, "ماكينة تغليف الخط الثاني")

        # تغيير التمييز يعيد توليد الاسم — الاسم الحر لا يمنع التوليد.
        recomposed = self.client.patch(
            f"/api/assets/assets/{asset_id}/?company={self.company.id}",
            {"distinguisher": "A-12"},
            format="json",
        )
        self.assertEqual(recomposed.status_code, 200, recomposed.content)
        self.assertIn("A-12", Asset.objects.get(pk=asset_id).name_ar)
