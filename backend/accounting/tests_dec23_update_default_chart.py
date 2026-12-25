"""أمر تحديث الدليل الافتراضي: يضيف الغائب للشركات القائمة بلا مساس بالمكتوب.

السيناريو الذي وُلد منه الأمر: شركة أُنشئت قبل إضافة 1410/6400/6401 للقالب
(``accounting.services.DEFAULT_CHART``)، ففئات أصولها بلا ربط وقيد الإهلاك
يُرفض. الأمر يعالجها بمعاينة أولًا ثم ``--apply``.
"""

from io import StringIO

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings, seed_default_chart
from assets.models import AssetCategory
from assets.services import DEFAULT_CATEGORIES, inherited_asset_accounts
from retail.tests import make_company

# الحسابات التي أُضيفت للقالب بعد أن كانت الشركة القديمة قد زُرعت.
LATE_CODES = ["1410", "6400", "6401"]


def _run(*args):
    out = StringIO()
    call_command("update_default_chart", *args, stdout=out)
    return out.getvalue()


class UpdateDefaultChartTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()

    def _make_old_company(self):
        """شركة قديمة: دليلها بلا حسابات الأصول المتأخرة، وبلا فئات أصول."""
        AssetCategory.objects.filter(company=self.company).delete()
        ChartOfAccount.objects.filter(company=self.company, code__in=LATE_CODES).delete()
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code__in=LATE_CODES).exists())
        self.assertEqual(AssetCategory.objects.filter(company=self.company).count(), 0)

    def _account_snapshot(self):
        return {
            account.code: (account.pk, account.name_ar, account.kind, account.is_active)
            for account in ChartOfAccount.objects.filter(company=self.company)
        }

    # ---------- 1) المعاينة لا تكتب ----------
    def test_dry_run_changes_nothing_and_names_the_missing_accounts(self):
        self._make_old_company()
        before = self._account_snapshot()

        output = _run("--company", str(self.company.pk))

        self.assertEqual(self._account_snapshot(), before)
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code__in=LATE_CODES).exists())
        self.assertEqual(AssetCategory.objects.filter(company=self.company).count(), 0)
        for code in LATE_CODES:
            self.assertIn(code, output)
        self.assertIn("لم يُكتب شيء", output)

    def test_dry_run_flag_is_the_default_and_never_writes(self):
        self._make_old_company()
        before = self._account_snapshot()

        _run("--company", str(self.company.pk), "--dry-run")

        self.assertEqual(self._account_snapshot(), before)
        self.assertEqual(AssetCategory.objects.filter(company=self.company).count(), 0)

    # ---------- 2) التنفيذ يضيف الناقص فقط ----------
    def test_apply_adds_only_the_missing_accounts_and_links_categories(self):
        self._make_old_company()
        before = self._account_snapshot()

        output = _run("--company", str(self.company.pk), "--apply")

        after = self._account_snapshot()
        # الحسابات الموجودة قبل الأمر لم يتغيّر منها شيء: نفس المفتاح والاسم والنوع.
        for code, snapshot in before.items():
            self.assertEqual(after[code], snapshot)
        self.assertEqual(set(after) - set(before), set(LATE_CODES))
        self.assertIn("نُفِّذ", output)

        # الفئات السبع أُنشئت ومربوطة بالحسابات القياسية.
        categories = {category.code: category for category in AssetCategory.objects.filter(company=self.company)}
        self.assertEqual(set(categories), {code for code, _name in DEFAULT_CATEGORIES})
        for category in categories.values():
            self.assertEqual(category.asset_account.code, "1400")
            self.assertEqual(category.accumulated_depreciation_account.code, "1410")
            self.assertEqual(category.depreciation_expense_account.code, "6400")
            self.assertEqual(category.disposal_gain_account.code, "4210")
            self.assertEqual(category.disposal_loss_account.code, "6401")

    def test_apply_links_existing_categories_that_had_no_accounts(self):
        """فئات أُنشئت قبل وجود 1410/6400/6401 في القالب: تُربط الآن."""
        AssetCategory.objects.filter(company=self.company).delete()
        ChartOfAccount.objects.filter(company=self.company, code__in=LATE_CODES).delete()
        category = AssetCategory.objects.create(company=self.company, code="vehicle", name_ar="سيارات ووسائل نقل")

        _run("--company", str(self.company.pk), "--apply")

        category.refresh_from_db()
        self.assertEqual(category.asset_account.code, "1400")
        self.assertEqual(category.accumulated_depreciation_account.code, "1410")
        self.assertEqual(category.depreciation_expense_account.code, "6400")
        self.assertEqual(category.disposal_loss_account.code, "6401")

    def test_apply_twice_is_a_no_op(self):
        self._make_old_company()
        _run("--company", str(self.company.pk), "--apply")
        snapshot = self._account_snapshot()
        categories_before = list(
            AssetCategory.objects.filter(company=self.company).order_by("code").values_list("code", flat=True)
        )

        output = _run("--company", str(self.company.pk), "--apply")

        self.assertEqual(self._account_snapshot(), snapshot)
        self.assertEqual(
            list(AssetCategory.objects.filter(company=self.company).order_by("code").values_list("code", flat=True)),
            categories_before,
        )
        self.assertIn("لا شيء يحتاج تحديثًا", output)

    # ---------- 3) شركة مكتملة: صفر إضافات ----------
    def test_company_with_full_chart_and_linked_categories_reports_zero_additions(self):
        seed_default_chart(self.company)
        from assets.services import seed_asset_categories

        seed_asset_categories(self.company)
        before = self._account_snapshot()

        output = _run("--company", str(self.company.pk), "--apply")

        self.assertEqual(self._account_snapshot(), before)
        self.assertEqual(AssetCategory.objects.filter(company=self.company).count(), len(DEFAULT_CATEGORIES))
        self.assertIn("حسابات مضافة: 0", output)
        self.assertIn("روابط منشأة: 0", output)

    # ---------- 4) الربط اليدوي لا يُمسّ ----------
    def test_manual_link_to_a_different_account_is_kept(self):
        self._make_old_company()
        custom = ChartOfAccount.objects.create(
            company=self.company,
            code="1490",
            name_ar="سيارات — حساب مخصص",
            kind=ChartOfAccount.Kind.ASSET,
        )
        category = AssetCategory.objects.create(
            company=self.company,
            code="vehicle",
            name_ar="سيارات ووسائل نقل",
            asset_account=custom,
        )

        _run("--company", str(self.company.pk), "--apply")

        category.refresh_from_db()
        self.assertEqual(category.asset_account_id, custom.pk)
        # وبقية الحقول الناقصة تُربط بالقياسي — لا يُترك الحقل ناقصًا بلا سبب.
        self.assertEqual(category.accumulated_depreciation_account.code, "1410")
        self.assertEqual(category.depreciation_expense_account.code, "6400")

    def test_child_category_inheriting_a_custom_parent_link_is_not_overwritten(self):
        """الربط الموروث فعّال: كتابة الحساب القياسي عليه كانت ستغيّر الحساب الفعلي."""
        self._make_old_company()
        custom = ChartOfAccount.objects.create(
            company=self.company,
            code="1495",
            name_ar="مباني — حساب مخصص",
            kind=ChartOfAccount.Kind.ASSET,
        )
        parent = AssetCategory.objects.create(
            company=self.company,
            code="building",
            name_ar="مبانٍ",
            asset_account=custom,
        )
        child = AssetCategory.objects.create(
            company=self.company,
            code="building_child",
            name_ar="مبانٍ إدارية",
            parent=parent,
        )

        _run("--company", str(self.company.pk), "--apply")

        child.refresh_from_db()
        # حساب الأصل المخصص للأب لم يُنسخ على الفرع، ولم يُكتب عليه القياسي.
        self.assertIsNone(child.asset_account_id)
        # وباقي الحقول: الأب رُبط بالقياسي، والفرع يرثه فعليًا — فلا يُكتب عليه
        # ربط صريح يقطع الوراثة (ولو كان الحساب نفسه اليوم).
        self.assertIsNone(child.accumulated_depreciation_account_id)
        inherited = inherited_asset_accounts(child)
        self.assertEqual(inherited["accumulated_depreciation_account"][0].code, "1410")
        self.assertEqual(inherited["asset_account"][0].pk, custom.pk)

    # ---------- الأثر على قيد الإهلاك ----------
    def test_depreciation_accounts_resolve_after_update(self):
        """العَرَض الأصلي: الفئة بلا ربط فقيد الإهلاك يُرفض — وبعد الأمر يمرّ."""
        from assets.services import resolve_asset_accounts

        self._make_old_company()
        category = AssetCategory.objects.create(company=self.company, code="vehicle", name_ar="سيارات ووسائل نقل")
        with self.assertRaises(ValueError):
            resolve_asset_accounts(self.company, category)

        _run("--company", str(self.company.pk), "--apply")

        category.refresh_from_db()
        accounts = resolve_asset_accounts(self.company, category)
        self.assertEqual(accounts["depreciation_expense_account"].code, "6400")
        self.assertEqual(accounts["accumulated_depreciation_account"].code, "1410")
        self.assertEqual(accounts["asset_account"].code, "1400")

    def test_old_chart_previews_then_links_the_two_missing_leave_accounts(self):
        settings = accounting_settings(self.company)
        settings.leave_provision_account = None
        settings.leave_provision_expense_account = None
        settings.notes_receivable_account = None
        settings.save(
            update_fields=[
                "leave_provision_account",
                "leave_provision_expense_account",
                "notes_receivable_account",
            ]
        )
        codes = {"2125", "6215"}
        ChartOfAccount.objects.filter(company=self.company, code__in=codes).delete()
        args = ("--company", str(self.company.pk))

        with CaptureQueriesContext(connection) as queries:
            output = _run(*args)
        self._assert_no_writes(queries)
        self.assertIn("مخصص الإجازات (الالتزام) ← 2125", output)
        self.assertIn("مصروف مخصص الإجازات (تقديري) ← 6215", output)
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code__in=codes).exists())

        _run(*args, "--apply")
        settings.refresh_from_db()
        self.assertEqual(settings.leave_provision_account.code, "2125")
        self.assertEqual(settings.leave_provision_expense_account.code, "6215")
        self.assertIsNone(settings.notes_receivable_account_id)

        with CaptureQueriesContext(connection) as queries:
            output = _run(*args, "--apply")
        self._assert_no_writes(queries)
        self.assertIn("لا شيء يحتاج تحديثًا", output)

    def _assert_no_writes(self, queries):
        writes = [q["sql"] for q in queries if q["sql"].lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))]
        self.assertEqual(writes, [])

    def test_link_only_update_fills_expense_without_overwriting_manual_liability_or_margin(self):
        from assets.services import seed_asset_categories

        seed_asset_categories(self.company)
        settings = accounting_settings(self.company)
        liability = ChartOfAccount.objects.get(company=self.company, code="2120")
        margin = ChartOfAccount.objects.get(company=self.company, code="1300")
        settings.leave_provision_account = liability
        settings.leave_provision_expense_account = None
        settings.lc_margin_account = margin
        settings.save(update_fields=["leave_provision_account", "leave_provision_expense_account", "lc_margin_account"])
        args = ("--company", str(self.company.pk))

        self.assertIn("مصروف مخصص الإجازات (تقديري) ← 6215", _run(*args))
        self.assertIn("روابط منشأة: 1", _run(*args, "--apply"))
        settings.refresh_from_db()
        self.assertEqual(settings.leave_provision_account_id, liability.pk)
        self.assertEqual(settings.leave_provision_expense_account.code, "6215")
        self.assertEqual(settings.lc_margin_account_id, margin.pk)

    def test_existing_custom_account_with_the_default_code_is_not_repurposed(self):
        settings = accounting_settings(self.company)
        settings.leave_provision_account = None
        settings.save(update_fields=["leave_provision_account"])
        ChartOfAccount.objects.filter(company=self.company, code="2125").update(name_ar="مخصص ضمان العقود")
        args = ("--company", str(self.company.pk))

        for flags in ((), ("--apply",)):
            output = _run(*args, *flags)
            self.assertIn("اربطه يدويًا", output)
            self.assertNotIn("مخصص الإجازات (الالتزام) ← 2125", output)
        settings.refresh_from_db()
        self.assertIsNone(settings.leave_provision_account_id)

    # ---------- المدخلات ----------
    def test_unknown_company_is_rejected(self):
        with self.assertRaises(CommandError):
            _run("--company", "999999")

    def test_apply_without_a_target_is_refused(self):
        """--apply بلا --company ولا --all كان يكتب على كل الشركات."""
        before = ChartOfAccount.objects.count()
        with self.assertRaises(CommandError):
            _run("--apply")
        self.assertEqual(ChartOfAccount.objects.count(), before)

    def test_preview_without_a_target_is_still_allowed(self):
        """المعاينة بلا هدف مسموحة: تقرأ ولا تكتب."""
        self._make_old_company()
        before = self._account_snapshot()
        output = _run()
        self.assertEqual(self._account_snapshot(), before)
        self.assertIn("معاينة لكل الشركات", output)

    def test_apply_and_dry_run_together_are_rejected(self):
        with self.assertRaises(CommandError):
            _run("--company", str(self.company.pk), "--apply", "--dry-run")
