"""هجرة الربط التلقائي: الحساب البنكي غير المربوط يصبح بنكًا ظاهرًا.

شكوى المالك: أنشأ حسابًا فرعيًا تحت البنك فلم يجده في الخزينة ولا في
مطابقة البنك. الهجرة تربط الحسابات القائمة بلا سجل، بلا تكرار للمربوط.
"""

import importlib

from django.apps import apps as django_apps
from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount

MIGRATION = importlib.import_module("treasury.migrations.0011_backfill_ledger_treasury_accounts")

# الهجرة تقرأ الموديلات من `apps` الممرَّر (الموديلات التاريخية وقت الترحيل).
# في الاختبار قاعدة البيانات على آخر الهجرات، فسجل التطبيقات الحيّ يعطي نفس
# الموديلات ونفس الأعمدة، ويُمرَّر هنا كما تمرّره هجرة Django نفسها.


class BackfillTreasuryLinkTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_unlinked_bank_account_gets_a_record_and_linked_one_is_untouched(self):
        bank = get_account(self.company, "1010")
        linked = TreasuryAccount.objects.create(
            company=self.company, name="البنك الرئيسي", kind=TreasuryAccount.Kind.BANK, account=bank
        )
        sub = ChartOfAccount.objects.create(
            company=self.company, code="1011", name_ar="بنك مصر", kind="asset", parent=bank
        )

        MIGRATION.link_unlinked_treasury_accounts(django_apps, None)

        created = TreasuryAccount.objects.get(company=self.company, account=sub)
        self.assertEqual(created.kind, TreasuryAccount.Kind.BANK)
        self.assertEqual(created.name, "بنك مصر")
        # المربوط أصلًا لم يتكرر، والحساب النقدي غير المربوط (1000) أُضيف.
        self.assertEqual(TreasuryAccount.objects.filter(account=bank).count(), 1)
        self.assertTrue(TreasuryAccount.objects.filter(account=get_account(self.company, "1000")).exists())
        self.assertEqual(linked.account_id, bank.pk)

    def test_running_twice_creates_nothing_new(self):
        get_account(self.company, "1010")
        MIGRATION.link_unlinked_treasury_accounts(django_apps, None)
        first = TreasuryAccount.objects.filter(company=self.company).count()
        MIGRATION.link_unlinked_treasury_accounts(django_apps, None)
        self.assertEqual(TreasuryAccount.objects.filter(company=self.company).count(), first)

    def test_company_without_cash_accounts_is_left_alone(self):
        ChartOfAccount.objects.filter(company=self.company, code__in=["1000", "1010"]).delete()

        MIGRATION.link_unlinked_treasury_accounts(django_apps, None)

        self.assertFalse(TreasuryAccount.objects.filter(company=self.company).exists())
