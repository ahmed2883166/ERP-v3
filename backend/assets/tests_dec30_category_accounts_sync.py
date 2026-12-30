"""سيناريو مزامنة حسابات فئة الأصول على أصولها القائمة، وأثرها على الإهلاك.

الحكاية: أصل اتُّخذ نقدًا في يناير وإهلاكه اترحّل على ٦٤٠٠ (مصروف) و١٤١٠
(مجمع). في فبراير الشركة فتحت حسابين أدق في نفس الشجرة (٦٤٥٠ مصروف إهلاك
المعدات، ١٤١٥ مجمع إهلاك المعدات) وربطتهما بالفئة وضغطت «مزامنة الحسابات».

المطلوب إثباته:
1. المزامنة توصل الحسابين الجديدين للأصل القائم (accounts_source = CATEGORY).
2. إهلاك فبراير يُرحَّل على الحسابين الجديدين.
3. إهلاك يناير يبقى كما هو: لا عكس ولا إعادة ترحيل بأثر رجعي.
4. الأصل الذي حدّد حساباته يدويًا لا تُمسّه المزامنة إلا بـ force.
"""

import datetime
from decimal import Decimal

from accounting.models import ChartOfAccount, JournalLine
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import run_monthly_depreciation
from assets.tests import ACQUISITION_DATE, AssetsTestBase


def _account_codes(entry):
    return {
        (line.account.code, "debit" if line.debit else "credit"): line.debit or line.credit
        for line in entry.lines.select_related("account")
    }


class CategoryAccountsSyncScenarioTests(AssetsTestBase):
    def setUp(self):
        super().setUp()
        self._fund(self.cash)
        self.asset_payload = self._create_asset(cost="120000", life=12)
        self._acquire_cash(self.asset_payload["id"])
        self.asset = Asset.objects.get(pk=self.asset_payload["id"])
        self.category = self._category()

    # ------------------------------------------------------------------ أدوات

    def _new_account(self, parent_code, code, name_ar, kind):
        parent = ChartOfAccount.objects.get(company=self.company, code=parent_code)
        return ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name_ar, kind=kind, parent=parent)

    def _depreciate(self, year, month):
        return run_monthly_depreciation(self.company, year, month, user=self.user)

    def _depreciation(self, period_month):
        return (
            AssetDepreciation.objects.filter(asset=self.asset, period_date__month=period_month)
            .select_related("journal_entry")
            .order_by("period_date")
            .first()
        )

    def _sync(self, category=None, force=False):
        category = category or self.category
        payload = {"force": True} if force else {}
        resp = self.client.post(
            f"/api/assets/categories/{category.id}/sync-accounts/?company={self.company.id}", payload, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    # ------------------------------------------------------------- السيناريو

    def test_january_depreciation_posts_on_the_old_accounts(self):
        self._depreciate(ACQUISITION_DATE.year, ACQUISITION_DATE.month)
        january = self._depreciation(ACQUISITION_DATE.month)
        self.assertIsNotNone(january, "لم يُرحَّل إهلاك يناير")
        self.assertEqual(january.amount, Decimal("10000.00"))
        sides = _account_codes(january.journal_entry)
        self.assertEqual(sides[("6400", "debit")], Decimal("10000.00"))
        self.assertEqual(sides[("1410", "credit")], Decimal("10000.00"))

    def test_sync_moves_existing_assets_to_the_new_accounts_and_next_month_follows(self):
        self._depreciate(ACQUISITION_DATE.year, ACQUISITION_DATE.month)
        january = self._depreciation(ACQUISITION_DATE.month)
        january_entry_id = january.journal_entry_id
        january_lines = _account_codes(january.journal_entry)

        # الحسابان الجديدان داخل نفس الشجرة.
        new_expense = self._new_account("6400", "6450", "مصروف إهلاك المعدات", ChartOfAccount.Kind.EXPENSE)
        new_accum = self._new_account("1410", "1415", "مجمع إهلاك المعدات", ChartOfAccount.Kind.ASSET)

        # تغيير حسابات الفئة ثم المزامنة من الشاشة.
        AssetCategory.objects.filter(pk=self.category.pk).update(
            depreciation_expense_account=new_expense, accumulated_depreciation_account=new_accum
        )
        result = self._sync()
        self.assertEqual(result["total"], 1, result)
        self.assertEqual(result["updated"], 1, result)

        self.asset.refresh_from_db()
        self.assertEqual(self.asset.depreciation_expense_account_id, new_expense.pk)
        self.assertEqual(self.asset.accumulated_depreciation_account_id, new_accum.pk)
        self.assertEqual(self.asset.accounts_source, Asset.AccountsSource.CATEGORY)

        # إهلاك الشهر التالي على الحسابين الجديدين.
        next_month = (ACQUISITION_DATE.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        self._depreciate(next_month.year, next_month.month)
        february = self._depreciation(next_month.month)
        self.assertIsNotNone(february, "لم يُرحَّل إهلاك الشهر التالي")
        sides = _account_codes(february.journal_entry)
        self.assertEqual(sides[("6450", "debit")], Decimal("10000.00"))
        self.assertEqual(sides[("1415", "credit")], Decimal("10000.00"))
        self.assertNotIn(("6400", "debit"), sides)

        # يناير كما هو: نفس القيد، بلا عكس ولا أثر رجعي.
        january.refresh_from_db()
        self.assertEqual(january.journal_entry_id, january_entry_id)
        self.assertEqual(_account_codes(january.journal_entry), january_lines)

        # مجمع الإهلاك التراكمي موزّع على الحسابين بقدر شهورهما.
        self.assertEqual(self._balance("1410"), Decimal("-10000.00"))
        self.assertEqual(self._balance("1415"), Decimal("-10000.00"))

    def test_manually_set_asset_is_skipped_until_force(self):
        manual_expense = self._new_account("6400", "6460", "مصروف إهلاك خاص", ChartOfAccount.Kind.EXPENSE)
        Asset.objects.filter(pk=self.asset.pk).update(
            accounts_source=Asset.AccountsSource.MANUAL, depreciation_expense_account=manual_expense
        )

        new_expense = self._new_account("6400", "6450", "مصروف إهلاك المعدات", ChartOfAccount.Kind.EXPENSE)
        new_accum = self._new_account("1410", "1415", "مجمع إهلاك المعدات", ChartOfAccount.Kind.ASSET)
        AssetCategory.objects.filter(pk=self.category.pk).update(
            depreciation_expense_account=new_expense, accumulated_depreciation_account=new_accum
        )

        result = self._sync()
        self.assertEqual(result["updated"], 0, result)
        self.assertEqual(result["skipped"], 1, result)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.depreciation_expense_account_id, manual_expense.pk)

        forced = self._sync(force=True)
        self.assertEqual(forced["updated"], 1, forced)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.depreciation_expense_account_id, new_expense.pk)

    def test_sync_does_not_reopen_or_restate_an_already_posted_month(self):
        """المزامنة لا تلمس قيدًا مرحّلًا: عدد قيود الإهلاك لا يزيد ولا يُعكس قيد."""
        self._depreciate(ACQUISITION_DATE.year, ACQUISITION_DATE.month)
        before = AssetDepreciation.objects.filter(asset=self.asset).count()
        entries_before = set(
            AssetDepreciation.objects.filter(asset=self.asset).values_list("journal_entry_id", flat=True)
        )

        new_expense = self._new_account("6400", "6450", "مصروف إهلاك المعدات", ChartOfAccount.Kind.EXPENSE)
        AssetCategory.objects.filter(pk=self.category.pk).update(depreciation_expense_account=new_expense)
        self._sync()

        self.assertEqual(AssetDepreciation.objects.filter(asset=self.asset).count(), before)
        self.assertEqual(
            set(AssetDepreciation.objects.filter(asset=self.asset).values_list("journal_entry_id", flat=True)),
            entries_before,
        )

    def _balance(self, code):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code)
        debits = sum((row.debit for row in rows), Decimal("0"))
        credits = sum((row.credit for row in rows), Decimal("0"))
        return (debits - credits).quantize(Decimal("0.01"))
