"""مفتاح ربط «عجز العهدة المحمَّل على الموظف»: ربط حساب قائم بلا إنشاء.

قاعدة المالك (٩ ديسمبر): البرنامج لا ينشئ حسابات في شجرة الشركة. هجرة 0024
كانت تُنشئ 1155 لكل شركة (get_or_create)؛ صارت لا-تفعل، والربط يأتي من
إعدادات المحاسبة. الاختبار يثبت أن هجرة 0035 تربط الحساب **الموجود** فقط،
ولا تنشئ حسابًا لشركة لا حساب لها.
"""

from importlib import import_module

from django.apps import apps as django_apps
from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import get_account
from retail.tests import make_company

MIGRATION_0035 = "accounting.migrations.0035_shortage_receivable_link"
MIGRATION_0024 = "accounting.migrations.0024_backfill_shortage_account_1155"


class ShortageLinkTests(TestCase):
    def setUp(self):
        self.company, _branch, _user = make_company()

    def test_existing_account_is_linked_without_creating_anything(self):
        account = get_account(self.company, "1155")
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.shortage_receivable_account = None
        settings_row.save(update_fields=["shortage_receivable_account"])
        import_module(MIGRATION_0035).link_existing_account(django_apps, None)
        settings_row.refresh_from_db()
        self.assertEqual(settings_row.shortage_receivable_account_id, account.pk)

    def test_no_account_is_created_for_a_company_without_one(self):
        account = get_account(self.company, "1155")
        account.delete()
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.shortage_receivable_account = None
        settings_row.save(update_fields=["shortage_receivable_account"])
        before = set(ChartOfAccount.objects.filter(company=self.company).values_list("code", flat=True))
        import_module(MIGRATION_0035).link_existing_account(django_apps, None)
        after = set(ChartOfAccount.objects.filter(company=self.company).values_list("code", flat=True))
        self.assertEqual(before, after)
        self.assertNotIn("1155", after)
        settings_row.refresh_from_db()
        self.assertIsNone(settings_row.shortage_receivable_account_id)

    def test_the_old_backfill_migration_no_longer_creates_accounts(self):
        account = get_account(self.company, "1155")
        account.delete()
        before = ChartOfAccount.objects.filter(company=self.company).count()
        import_module(MIGRATION_0024).backfill_1155(django_apps, None)
        self.assertEqual(ChartOfAccount.objects.filter(company=self.company).count(), before)
