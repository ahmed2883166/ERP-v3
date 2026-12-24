"""حسابات الأصل الخمسة: رسالة تسمّي السبب بدل «معرف العنصر غير صالح».

عيب أحمد (٢٤ ديسمبر): «صلحت خانة الأصل… الحقل مش بيتعرف على الـAPI». السبب
المُعاد إنتاجه: الحساب المختار من دليل شركة ثانية كان يُضيَّق به استعلام
الحقل، فيصير المفتاح «غير موجود» ويقرأ المستخدم رسالة عامة عن معرّف عنصر
غير صالح — لا أحد يقول له إن الحساب تابع لشركة أخرى.

السلوك المطلوب (ومُختبَر هنا):
- حساب من نفس الشركة يُحفظ على الفئة وعلى الأصل.
- حساب من شركة أخرى يُرفض ٤٠٠ برسالة عربية تسمّي الحقل والحساب والسبب،
  ولا يُحفظ شيء.
"""

from accounting.models import ChartOfAccount

from .tests import AssetsTestBase, make_company


class AssetAccountCompanyTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        # شركة ثانية بحساباتها: نفس الأكواد، مفاتيح مختلفة — أي نفس الحساب
        # في دليل شركة أخرى.
        self.other_company, _branch, _user, _roles = make_company("other-admin")

    def _own(self, code):
        return ChartOfAccount.objects.get(company=self.company, code=code)

    def _other(self, code):
        return ChartOfAccount.objects.get(company=self.other_company, code=code)

    # ————— الحالة السليمة —————

    def test_category_saves_own_company_accounts(self):
        category = self._category("equipment")
        payload = {
            "asset_account": self._own("1400").id,
            "accumulated_depreciation_account": self._own("1410").id,
            "depreciation_expense_account": self._own("6400").id,
            "disposal_gain_account": self._own("4210").id,
            "disposal_loss_account": self._own("6401").id,
        }
        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}", payload, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        category.refresh_from_db()
        for field, account_id in payload.items():
            self.assertEqual(getattr(category, f"{field}_id"), account_id, field)

    def test_asset_saves_own_company_accounts_on_create_and_update(self):
        account = self._own("6400")
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category("equipment").id,
                "acquisition_date": "2027-01-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "depreciation_expense_account": account.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["depreciation_expense_account"], account.id)

        gain = self._own("4210")
        resp = self.client.patch(
            f"/api/assets/assets/{resp.data['id']}/?company={self.company.id}",
            {"disposal_gain_account": gain.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["disposal_gain_account"], gain.id)

    # ————— حساب شركة أخرى: رفض برسالة واضحة —————

    def _assert_clear_company_error(self, resp, field, account):
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data[field])
        # السبب مذكور صراحةً، ومع الحقل والحساب — لا «معرف العنصر غير صالح».
        self.assertIn("شركة أخرى", message)
        self.assertIn(account.code, message)
        self.assertNotIn("غير موجود", message)

    def test_category_refuses_other_company_account_with_reason(self):
        category = self._category("equipment")
        before = category.asset_account_id
        other = self._other("1400")
        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"asset_account": other.id},
            format="json",
        )
        self._assert_clear_company_error(resp, "asset_account", other)
        category.refresh_from_db()
        self.assertEqual(category.asset_account_id, before)

    def test_asset_create_refuses_other_company_account_with_reason(self):
        other = self._other("6400")
        from .models import Asset

        before = Asset.objects.filter(company=self.company).count()
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": self._category("equipment").id,
                "acquisition_date": "2027-01-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "depreciation_expense_account": other.id,
            },
            format="json",
        )
        self._assert_clear_company_error(resp, "depreciation_expense_account", other)
        self.assertEqual(Asset.objects.filter(company=self.company).count(), before)

    def test_asset_update_refuses_other_company_account_with_reason(self):
        asset = self._create_asset()
        other = self._other("4210")
        resp = self.client.patch(
            f"/api/assets/assets/{asset['id']}/?company={self.company.id}",
            {"disposal_gain_account": other.id},
            format="json",
        )
        self._assert_clear_company_error(resp, "disposal_gain_account", other)
        from .models import Asset

        saved = Asset.objects.get(pk=asset["id"])
        self.assertNotEqual(saved.disposal_gain_account_id, other.id)
