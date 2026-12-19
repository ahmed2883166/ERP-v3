"""1155 على شركة دليلها أقدم من الحساب: الميجريشن ينشئه، والتقرير لا ينشئه."""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from retail.tests import make_company


class ShortageAccountBackfillTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # شركة أنشئت قبل إضافة الحساب إلى DEFAULT_CHART.
        ChartOfAccount.objects.filter(company=self.company, code="1155").delete()

    def _run_migration(self):
        import importlib

        module = importlib.import_module("accounting.migrations.0024_backfill_shortage_account_1155")
        module.backfill_1155(__import__("django.apps", fromlist=["apps"]).apps, None)

    def test_migration_creates_the_account_on_an_older_chart(self):
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="1155").exists())
        self._run_migration()
        account = ChartOfAccount.objects.get(company=self.company, code="1155")
        self.assertEqual(account.kind, ChartOfAccount.Kind.ASSET)
        self.assertEqual(account.control_role, "1155")

    def test_migration_is_idempotent_and_keeps_a_customised_account(self):
        ChartOfAccount.objects.create(
            company=self.company,
            code="1155",
            name_ar="عجز عهدة — اسم مخصص",
            kind=ChartOfAccount.Kind.ASSET,
        )
        self._run_migration()
        self._run_migration()
        accounts = ChartOfAccount.objects.filter(company=self.company, code="1155")
        self.assertEqual(accounts.count(), 1)
        self.assertEqual(accounts.get().name_ar, "عجز عهدة — اسم مخصص")

    def test_report_does_not_create_accounts(self):
        from reports.services import balance_sheet

        before = ChartOfAccount.objects.filter(company=self.company).count()
        balance_sheet(self.company, self.company.fiscal_years.first().start_date, None)
        self.assertEqual(ChartOfAccount.objects.filter(company=self.company).count(), before)

    def test_balance_sheet_reads_the_backfilled_account(self):
        from accounting.services import post_journal, get_account
        from reports.services import balance_sheet

        self._run_migration()
        cash = get_account(self.company, "1000")
        post_journal(
            company=self.company,
            entry_date=self.company.fiscal_years.first().start_date,
            description="عجز عهدة",
            lines=[
                {"account": get_account(self.company, "1155"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": cash, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            # الخزينة تبدأ صفرًا في الاختبار: القيد يُنزل 1000 تحت الصفر.
            confirm_negative_treasury=True,
        )
        report = balance_sheet(self.company, self.company.fiscal_years.first().start_date, None)
        self.assertTrue(report)

    def test_rollback_deletes_nothing(self):
        """التراجع لا يمسح حسابًا: الشبه ليس إثباتًا على مصدره."""
        import importlib

        from django.apps import apps as django_apps

        ChartOfAccount.objects.filter(company=self.company, code="1155").delete()
        self._run_migration()
        module = importlib.import_module("accounting.migrations.0024_backfill_shortage_account_1155")
        module.drop_1155(django_apps, None)
        self.assertTrue(ChartOfAccount.objects.filter(company=self.company, code="1155").exists())
