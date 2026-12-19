"""شجرة تصنيفات الأصول: الأصل يُختار من الشجرة، واسمه مولّد لا مكتوب.

الشاشة ما بقتش تطلب اسم الأصل: المستخدم بيختار الفئة الفرعية (الورقة) من
شجرة التصنيفات، والاسم يتولّد = مسار الفئة + كود الأصل + التمييز (لوحة/
سيريال) إن وُجد. الفئة اللي ليها فروع تجميع فقط — ما تختارش كأصل، لأن
التصنيف هو اللي بيحدد الإهلاك والعمر والحسابات.
"""

from assets.models import Asset, AssetCategory

from .tests import AssetsTestBase


class CategoryTreeNamingTests(AssetsTestBase):
    def _tree(self):
        """شجرة: سيارات (أعلى) ← سيارات ركوب (ورقة)."""
        root = self._category("vehicle")
        leaf = AssetCategory.objects.create(
            company=self.company, code="vehicles-passenger", name_ar="سيارات ركوب", parent=root
        )
        return root, leaf

    def _post_asset(self, category, *, distinguisher=None):
        payload = {
            "branch": self.branch.id,
            "category": category.id,
            "acquisition_date": "2026-12-01",
            "original_cost": "120000",
            "salvage_value": "0",
            "useful_life_months": 12,
        }
        if distinguisher is not None:
            payload["distinguisher"] = distinguisher
        return self.client.post(f"/api/assets/assets/?company={self.company.id}", payload, format="json")

    def test_category_path_is_full_chain(self):
        root, leaf = self._tree()
        self.assertEqual(root.path_label, root.name_ar)
        self.assertEqual(leaf.path_label, f"{root.name_ar} / {leaf.name_ar}")
        self.assertTrue(root.has_children)
        self.assertFalse(leaf.has_children)

    def test_asset_name_is_generated_from_tree_path_and_code(self):
        _root, leaf = self._tree()

        resp = self._post_asset(leaf, distinguisher="أ ب ج 123")

        self.assertEqual(resp.status_code, 201, resp.content)
        asset = Asset.objects.get(pk=resp.data["id"])
        self.assertEqual(asset.name_ar, f"{leaf.path_label} — {asset.code} — أ ب ج 123")

    def test_typed_name_is_rejected(self):
        _root, leaf = self._tree()

        resp = self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": leaf.id,
                "name_ar": "اسم من دماغي",
                "acquisition_date": "2026-12-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )

        # الاسم مش حقل كتابة: القيمة المرسلة تُرفض صراحة بدل ما تُحفظ بصمت.
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("name_ar", resp.data)

    def test_parent_category_cannot_be_used_for_an_asset(self):
        root, _leaf = self._tree()

        resp = self._post_asset(root)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فئة أعلى", str(resp.data))

    def test_duplicate_distinguisher_in_same_category_is_rejected(self):
        _root, leaf = self._tree()
        first = self._post_asset(leaf, distinguisher="لوحة 123")
        self.assertEqual(first.status_code, 201, first.content)

        second = self._post_asset(leaf, distinguisher="لوحة 123")

        self.assertEqual(second.status_code, 400, second.content)

    def test_same_distinguisher_in_another_category_is_allowed(self):
        _root, leaf = self._tree()
        other = AssetCategory.objects.create(
            company=self.company, code="vehicles-trucks", name_ar="شاحنات", parent=_root
        )
        self.assertEqual(self._post_asset(leaf, distinguisher="لوحة 123").status_code, 201)

        resp = self._post_asset(other, distinguisher="لوحة 123")

        self.assertEqual(resp.status_code, 201, resp.content)

    def test_legacy_asset_with_free_name_keeps_its_name(self):
        """أصل قديم باسم حر: يفضل شغال، وتعديل حقل تاني ما بيعيدش تسميته."""
        _root, leaf = self._tree()
        created = self._post_asset(leaf)
        self.assertEqual(created.status_code, 201, created.content)
        # محاكاة أصل قديم: الاسم اتكتب بالإيد قبل شجرة التصنيفات.
        Asset.objects.filter(pk=created.data["id"]).update(name_ar="معدة قديمة بالاسم الحر")

        resp = self.client.patch(
            f"/api/assets/assets/{created.data['id']}/?company={self.company.id}",
            {"location": "المخزن ب"},
            format="json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        asset = Asset.objects.get(pk=created.data["id"])
        self.assertEqual(asset.name_ar, "معدة قديمة بالاسم الحر")


class CategoryAccountInheritanceTests(AssetsTestBase):
    """الحسابات تورث في الشجرة: الفرع بلا حساب ياخد حساب الأب لحد الجذر."""

    def _grand(self, accounts):
        grand = AssetCategory.objects.create(company=self.company, code="veh-root", name_ar="مركبات")
        for field, account in accounts.items():
            setattr(grand, field, account)
        grand.save()
        return grand

    def _account(self, code):
        from accounting.models import ChartOfAccount

        return ChartOfAccount.objects.get(company=self.company, code=code)

    def _post_asset(self, category, **extra):
        payload = {
            "branch": self.branch.id,
            "category": category.id,
            "acquisition_date": "2026-12-01",
            "original_cost": "1000",
            "salvage_value": "0",
            "useful_life_months": 12,
        }
        payload.update(extra)
        return self.client.post(f"/api/assets/assets/?company={self.company.id}", payload, format="json")

    def test_child_without_accounts_inherits_from_parent(self):
        parent = AssetCategory.objects.create(
            company=self.company,
            code="veh-p",
            name_ar="سيارات",
            asset_account=self._account("1400"),
            accumulated_depreciation_account=self._account("1410"),
            depreciation_expense_account=self._account("6400"),
            disposal_gain_account=self._account("4210"),
            disposal_loss_account=self._account("6401"),
        )
        child = AssetCategory.objects.create(company=self.company, code="veh-c", name_ar="ركوب", parent=parent)

        resp = self._post_asset(child)

        self.assertEqual(resp.status_code, 201, resp.content)
        asset = Asset.objects.get(pk=resp.data["id"])
        self.assertEqual(asset.asset_account_id, parent.asset_account_id)

    def test_child_with_own_account_wins_over_parent(self):
        parent = AssetCategory.objects.create(
            company=self.company,
            code="veh-p2",
            name_ar="سيارات",
            asset_account=self._account("1400"),
            accumulated_depreciation_account=self._account("1410"),
            depreciation_expense_account=self._account("6400"),
            disposal_gain_account=self._account("4210"),
            disposal_loss_account=self._account("6401"),
        )
        own = self._account("1400")
        child = AssetCategory.objects.create(
            company=self.company,
            code="veh-c2",
            name_ar="ركوب",
            parent=parent,
            asset_account=own,
        )

        resp = self._post_asset(child)

        self.assertEqual(resp.status_code, 201, resp.content)
        asset = Asset.objects.get(pk=resp.data["id"])
        self.assertEqual(asset.asset_account_id, own.pk)

    def test_root_without_accounts_is_refused_with_a_named_message(self):
        lonely = AssetCategory.objects.create(company=self.company, code="veh-alone", name_ar="مركبات بلا حسابات")

        resp = self._post_asset(lonely)

        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data)
        self.assertIn("حساب الأصل", message)
        self.assertIn(lonely.name_ar, message)
        self.assertFalse(Asset.objects.filter(category=lonely).exists())

    def test_three_level_chain_reaches_the_root(self):
        grand = self._grand(
            {
                "asset_account": self._account("1400"),
                "accumulated_depreciation_account": self._account("1410"),
                "depreciation_expense_account": self._account("6400"),
                "disposal_gain_account": self._account("4210"),
                "disposal_loss_account": self._account("6401"),
            }
        )
        middle = AssetCategory.objects.create(company=self.company, code="veh-mid", name_ar="سيارات", parent=grand)
        leaf = AssetCategory.objects.create(company=self.company, code="veh-leaf", name_ar="ركوب", parent=middle)

        resp = self._post_asset(leaf)

        self.assertEqual(resp.status_code, 201, resp.content)
        asset = Asset.objects.get(pk=resp.data["id"])
        self.assertEqual(asset.asset_account_id, grand.asset_account_id)

    def test_category_payload_reports_inherited_accounts(self):
        grand = self._grand(
            {
                "asset_account": self._account("1400"),
                "accumulated_depreciation_account": self._account("1410"),
                "depreciation_expense_account": self._account("6400"),
                "disposal_gain_account": self._account("4210"),
                "disposal_loss_account": self._account("6401"),
            }
        )
        leaf = AssetCategory.objects.create(company=self.company, code="veh-leaf2", name_ar="ركوب", parent=grand)

        resp = self.client.get(f"/api/assets/categories/{leaf.id}/?company={self.company.id}")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["inherited_accounts"]["asset_account"]["from_name"], grand.name_ar)
        self.assertEqual(resp.data["missing_accounts"], [])
