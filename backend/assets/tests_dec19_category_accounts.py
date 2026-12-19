"""بذر فئات الأصول: تُربط بالحسابات القياسية الموجودة، والفاضي يُسمّى صراحة.

قبل: الفئات السبع تُزرع بلا أي حساب، فأول إهلاك يفشل لحد ما العميل يربط
1400 / 1410 / 6400 بيده، مع إنها حسابات قياسية موجودة في الدليل.

بعد: الفئة الجديدة تُربط بالحساب القياسي لو موجود في دليل الشركة. ولو
الحساب مش موجود، يُترك الحقل فاضي (لا يُنشأ حساب في شجرة العميل) ويظهر
الاسم الناقص في ``missing_asset_category_accounts``، والإهلاك يرفع رسالة
بتقول الحساب الناقص بالكود.
"""

from django.test import TestCase

from accounting.services import seed_default_chart
from assets.models import AssetCategory
from assets.services import (
    missing_asset_category_accounts,
    seed_asset_categories,
    standard_asset_accounts,
)
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name


class AssetCategoryAccountsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(cls.company)

    def test_new_categories_are_linked_to_the_standard_accounts(self):
        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).order_by("code").first()
        self.assertIsNotNone(category.asset_account_id)
        self.assertEqual(category.asset_account.code, "1400")
        self.assertEqual(category.accumulated_depreciation_account.code, "1410")
        self.assertEqual(category.depreciation_expense_account.code, "6400")
        self.assertEqual(missing_asset_category_accounts(category), [])

    def test_missing_account_leaves_the_field_empty_and_names_it(self):
        # دليل بلا حساب مجمع الإهلاك 1410: الفئة تُزرع بباقي الحسابات،
        # والحقل الفاضي يُسمّى في التقرير بدل أن يُنشئ البرنامج حسابًا.
        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="1410").delete()
        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).order_by("code").first()
        self.assertIsNone(category.accumulated_depreciation_account_id)
        self.assertEqual(category.asset_account.code, "1400")
        self.assertIn("حساب مجمع الإهلاك", missing_asset_category_accounts(category))

    def test_standard_account_lookup_reports_what_is_absent(self):
        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="6400").delete()
        resolved = standard_asset_accounts(self.company)
        self.assertIsNone(resolved["depreciation_expense_account"])
        self.assertIsNotNone(resolved["asset_account"])

    def test_existing_categories_are_not_rewritten(self):
        seed_asset_categories(self.company)
        category = AssetCategory.objects.filter(company=self.company).order_by("code").first()
        category.asset_account = None
        category.save(update_fields=["asset_account"])
        seed_asset_categories(self.company)
        category.refresh_from_db()
        self.assertIsNone(category.asset_account_id)
