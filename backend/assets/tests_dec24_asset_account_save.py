"""إعادة إنتاج عيب أحمد (٢٤ ديسمبر): «خانة حساب الأصل مش بتتحفظ».

الشاشة: شاشة الأصول ← «فئات الأصول وحساباتها» (الشبكة اللي بتحفظ على
`/assets/categories/<id>/`) وشاشة الأصل نفسه (`/assets/assets/<id>/`).

كل اختبار هنا يمشي نفس مسار الشاشة: يختار حسابًا، يحفظ، **يعيد القراءة
من نفس الـendpoint اللي الشاشة بتقرأ منه** (القائمة المُصفَّحة للفئات،
والسجل للأصول)، ويتأكد إن القيمة اللي رجعت هي نفسها اللي اتحفظت.
"""

from accounting.models import ChartOfAccount

from .tests import AssetsTestBase


class AssetAccountSaveTests(AssetsTestBase):
    def _account(self, code, name_ar, parent=None, kind="asset"):
        return ChartOfAccount.objects.create(
            company=self.company,
            code=code,
            name_ar=name_ar,
            kind=kind,
            parent=parent,
        )

    def _category_row(self, category_id):
        resp = self.client.get(f"/api/assets/categories/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        for row in rows:
            if row["id"] == category_id:
                return row
        self.fail(f"الفئة {category_id} مش في قائمة الشاشة")

    # ————— فئة الأصل —————

    def test_category_asset_account_survives_save_and_list_reload(self):
        category = self._category("equipment")
        parent = ChartOfAccount.objects.get(company=self.company, code="1400")
        sub = self._account("1400-01", "سيارات ركوب", parent=parent)

        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"asset_account": sub.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["asset_account"], sub.id)

        row = self._category_row(category.id)
        self.assertEqual(row["asset_account"], sub.id, "القائمة رجّعت الحقل فاضي بعد الحفظ")

    def test_category_saves_all_five_accounts_together(self):
        """الشبكة بتبعت الخمسة مع بعض — كلهم لازم يرجعوا من القائمة."""
        category = self._category("equipment")
        payload = {
            "asset_account": self._account("1400-02", "أثاث", parent=self._acc("1400")).id,
            "accumulated_depreciation_account": self._account("1410-02", "مجمع الأثاث", parent=self._acc("1410")).id,
            "depreciation_expense_account": self._account(
                "6400-02", "إهلاك الأثاث", parent=self._acc("6400"), kind="expense"
            ).id,
            "disposal_gain_account": self._account(
                "4210-02", "أرباح بيع أثاث", parent=self._acc("4210"), kind="revenue"
            ).id,
            "disposal_loss_account": self._account(
                "6401-02", "خسائر استبعاد أثاث", parent=self._acc("6401"), kind="expense"
            ).id,
        }
        resp = self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}", payload, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        row = self._category_row(category.id)
        for field, account_id in payload.items():
            self.assertEqual(row[field], account_id, field)

    def _acc(self, code):
        return ChartOfAccount.objects.get(company=self.company, code=code)

    # ————— الأصل نفسه —————

    def test_asset_create_with_chosen_account_survives_list_and_retrieve(self):
        account = self._acc("1400")
        category = self._category("equipment")
        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": category.id,
                "acquisition_date": "2027-01-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
                "asset_account": account.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        asset_id = resp.data["id"]
        self.assertEqual(resp.data["asset_account"], account.id)

        listing = self.client.get(f"/api/assets/assets/?company={self.company.id}")
        rows = listing.data["results"] if isinstance(listing.data, dict) else listing.data
        row = next(r for r in rows if r["id"] == asset_id)
        self.assertEqual(row["asset_account"], account.id)
        self.assertEqual(row["accounts_source"], "MANUAL")

    def test_asset_update_account_before_acquisition_survives_reload(self):
        asset = self._create_asset()
        account = self._acc("1400")
        resp = self.client.patch(
            f"/api/assets/assets/{asset['id']}/?company={self.company.id}",
            {"asset_account": account.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        detail = self.client.get(f"/api/assets/assets/{asset['id']}/?company={self.company.id}")
        self.assertEqual(detail.data["asset_account"], account.id)
        self.assertEqual(detail.data["accounts_source"], "MANUAL")
