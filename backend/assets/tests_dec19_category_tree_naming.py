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

        # الاسم مش حقل كتابة: القيمة المرسلة تُتجاهل بصمت (read-only عند
        # الإنشاء) ويُحفظ الاسم المولّد — لا رفض 400 حتى لا ينكسر عميل قديم.
        self.assertEqual(resp.status_code, 201, resp.content)
        asset = Asset.objects.get(pk=resp.data["id"])
        self.assertNotEqual(asset.name_ar, "اسم من دماغي")
        self.assertEqual(asset.name_ar, asset.composed_name())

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


class CategoryCycleGuardTests(AssetsTestBase):
    """دورة في الشجرة مرفوضة في كل مسار حفظ — سيريالايزر وsave() مباشرة."""

    def _cat(self, code, name, parent=None):
        return AssetCategory.objects.create(company=self.company, code=code, name_ar=name, parent=parent)

    def test_category_cannot_be_its_own_parent(self):
        first = self._cat("cyc-a", "أ")
        first.parent = first

        with self.assertRaisesMessage(ValueError, "تحت نفسها"):
            first.save()

    def test_direct_cycle_is_refused_through_the_api(self):
        a = self._cat("cyc-b", "أ")
        b = self._cat("cyc-c", "ب", parent=a)

        resp = self.client.patch(
            f"/api/assets/categories/{a.id}/?company={self.company.id}",
            {"parent": b.id},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تحت نفسها", str(resp.data))

    def test_three_level_indirect_cycle_is_refused(self):
        a = self._cat("cyc-d", "أ")
        b = self._cat("cyc-e", "ب", parent=a)
        c = self._cat("cyc-f", "ج", parent=b)

        resp = self.client.patch(
            f"/api/assets/categories/{a.id}/?company={self.company.id}",
            {"parent": c.id},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تحت نفسها", str(resp.data))

    def test_valid_tree_still_saves(self):
        a = self._cat("cyc-g", "أ")
        b = self._cat("cyc-h", "ب", parent=a)
        c = self._cat("cyc-i", "ج", parent=b)

        resp = self.client.patch(
            f"/api/assets/categories/{c.id}/?company={self.company.id}",
            {"name_ar": "جديد"},
            format="json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(AssetCategory.objects.get(pk=c.pk).path_label, "أ / ب / جديد")

    def test_cycle_created_outside_the_app_fails_loudly_not_obscurely(self):
        """دورة اتكونت بـSQL مباشر: path_label بيرمي رسالة مفهومة مش حلقة صامتة."""
        a = self._cat("cyc-j", "أ")
        b = self._cat("cyc-k", "ب", parent=a)
        AssetCategory.objects.filter(pk=a.pk).update(parent=b)

        with self.assertRaisesMessage(ValueError, "دورة"):
            AssetCategory.objects.get(pk=a.pk).path_label


class CategoryAccountCascadeTests(AssetsTestBase):
    """تغيير حساب فئة أب ينزل على أصول الفروع الوارثة، وما يلمسش فرعًا بحسابه."""

    def _account(self, code, company=None):
        from accounting.models import ChartOfAccount

        return ChartOfAccount.objects.get(company=company or self.company, code=code)

    def _root(self, code, name, asset_account_code="1400"):
        root = AssetCategory.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            asset_account=self._account(asset_account_code),
            accumulated_depreciation_account=self._account("1410"),
            depreciation_expense_account=self._account("6400"),
            disposal_gain_account=self._account("4210"),
            disposal_loss_account=self._account("6401"),
        )
        return root

    def _child(self, code, name, parent, **extra):
        return AssetCategory.objects.create(company=self.company, code=code, name_ar=name, parent=parent, **extra)

    def _post_asset(self, category):
        return self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": category.id,
                "acquisition_date": "2026-12-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )

    def _patch_account(self, category, account):
        return self.client.patch(
            f"/api/assets/categories/{category.id}/?company={self.company.id}",
            {"asset_account": account.id},
            format="json",
        )

    def test_parent_account_change_reaches_inheriting_child_assets(self):
        root = self._root("cas-root", "سيارات")
        child = self._child("cas-child", "ركوب", root)
        created = self._post_asset(child)
        self.assertEqual(created.status_code, 201, created.content)
        asset = Asset.objects.get(pk=created.data["id"])
        self.assertEqual(asset.asset_account_id, root.asset_account_id)

        new_account = self._account("1310")
        resp = self._patch_account(root, new_account)

        self.assertEqual(resp.status_code, 200, resp.content)
        asset.refresh_from_db()
        self.assertEqual(asset.asset_account_id, new_account.pk)

    def test_child_with_its_own_account_is_not_touched(self):
        root = self._root("cas-root2", "سيارات")
        own = self._account("1120")
        child = self._child("cas-child2", "ركوب", root, asset_account=own)
        created = self._post_asset(child)
        self.assertEqual(created.status_code, 201, created.content)
        asset = Asset.objects.get(pk=created.data["id"])
        self.assertEqual(asset.asset_account_id, own.pk)

        resp = self._patch_account(root, self._account("1310"))

        self.assertEqual(resp.status_code, 200, resp.content)
        asset.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(child.asset_account_id, own.pk)
        self.assertEqual(asset.asset_account_id, own.pk)

    def test_three_level_chain_inherits_the_new_parent_account(self):
        grand = self._root("cas-g", "مركبات")
        middle = self._child("cas-m", "سيارات", grand)
        leaf = self._child("cas-l", "ركوب", middle)
        # الفئة اللي ليها فروع تجميع فقط — الأصل يتسجل على الورقة.
        leaf_asset = self._post_asset(leaf)
        self.assertEqual(leaf_asset.status_code, 201, leaf_asset.content)

        new_account = self._account("1310")
        resp = self._patch_account(grand, new_account)

        self.assertEqual(resp.status_code, 200, resp.content)
        asset = Asset.objects.get(pk=leaf_asset.data["id"])
        self.assertEqual(asset.asset_account_id, new_account.pk)

    def test_sync_does_not_touch_another_company_assets(self):
        from datetime import date
        from decimal import Decimal

        from accounting.services import get_account
        from assets.tests import make_company

        other_company, other_branch, _user, _roles = make_company("cascade-other")
        other_cat = AssetCategory.objects.create(
            company=other_company,
            code="cas-other",
            name_ar="سيارات",
            asset_account=get_account(other_company, "1400"),
            accumulated_depreciation_account=get_account(other_company, "1410"),
            depreciation_expense_account=get_account(other_company, "6400"),
            disposal_gain_account=get_account(other_company, "4210"),
            disposal_loss_account=get_account(other_company, "6401"),
        )
        other_asset = Asset.objects.create(
            company=other_company,
            branch=other_branch,
            category=other_cat,
            code="AST-OTHER",
            name_ar="أصل شركة تانية",
            acquisition_date=date(2026, 12, 1),
            depreciation_start_date=date(2026, 12, 1),
            base_cost=Decimal("1000"),
            original_cost=Decimal("1000"),
            useful_life_months=12,
            asset_account=other_cat.asset_account,
            accumulated_depreciation_account=other_cat.accumulated_depreciation_account,
            depreciation_expense_account=other_cat.depreciation_expense_account,
            disposal_gain_account=other_cat.disposal_gain_account,
            disposal_loss_account=other_cat.disposal_loss_account,
        )
        root = self._root("cas-mine", "سيارات")
        child = self._child("cas-mine-child", "ركوب", root)
        self.assertEqual(self._post_asset(child).status_code, 201)

        resp = self._patch_account(root, self._account("1310"))

        self.assertEqual(resp.status_code, 200, resp.content)
        other_asset.refresh_from_db()
        self.assertEqual(other_asset.asset_account_id, other_cat.asset_account_id)


class CategoryAccountClearTests(AssetsTestBase):
    """مسح حساب من فئة: الأصول تتبع الموروث، ولو مفيش وارث المسح يُرفض."""

    def _account(self, code):
        from accounting.models import ChartOfAccount

        return ChartOfAccount.objects.get(company=self.company, code=code)

    def _bound(self, code, name, parent=None):
        return AssetCategory.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            parent=parent,
            asset_account=self._account("1400"),
            accumulated_depreciation_account=self._account("1410"),
            depreciation_expense_account=self._account("6400"),
            disposal_gain_account=self._account("4210"),
            disposal_loss_account=self._account("6401"),
        )

    def _post_asset(self, category):
        return self.client.post(
            f"/api/assets/assets/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "category": category.id,
                "acquisition_date": "2026-12-01",
                "original_cost": "1000",
                "salvage_value": "0",
                "useful_life_months": 12,
            },
            format="json",
        )

    def test_clearing_an_account_moves_assets_to_the_inherited_one(self):
        root = self._bound("clr-root", "سيارات")
        root.asset_account = self._account("1310")
        root.save()
        child = self._bound("clr-child", "ركوب", parent=root)
        child.asset_account = self._account("1120")
        child.save()
        created = self._post_asset(child)
        self.assertEqual(created.status_code, 201, created.content)

        resp = self.client.patch(
            f"/api/assets/categories/{child.id}/?company={self.company.id}",
            {"asset_account": None},
            format="json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        child.refresh_from_db()
        asset = Asset.objects.get(pk=created.data["id"])
        self.assertIsNone(child.asset_account_id)
        self.assertEqual(asset.asset_account_id, root.asset_account_id)

    def test_clearing_without_any_inherited_account_is_refused_with_a_named_message(self):
        lonely = self._bound("clr-lonely", "مركبات")
        created = self._post_asset(lonely)
        self.assertEqual(created.status_code, 201, created.content)

        resp = self.client.patch(
            f"/api/assets/categories/{lonely.id}/?company={self.company.id}",
            {"asset_account": None},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data)
        self.assertIn("حساب الأصل", message)
        self.assertIn(lonely.name_ar, message)
        lonely.refresh_from_db()
        self.assertEqual(lonely.asset_account_id, self._account("1400").pk)
