"""قراءات التقارير على شجرة مخصصة: من الربط لا من الكود القياسي.

الترحيل كان محلولًا في هذه المسارات، لكن التقرير كان يقرأ 1200/2210/5100/
4710/4720 بالكود فيطلع صفرًا (أو يقسم الحركة) على شجرة بأكواد مختلفة.
`linked_account_code` تحلّ الدور من الربط، وتقع على الكود القياسي فقط إن
لم يكن الحقل مربوطًا أو غير موجود في هذه النسخة.
"""

import datetime

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import accounting_settings, linked_account_code, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class ReportReadsLinkedAccountsTests(TestCase):
    def _company(self, pairs):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        row = accounting_settings(company)
        for old, new, field in pairs:
            if not hasattr(row, field):
                self.skipTest(f"الحقل {field} غير موجود في هذه النسخة — يُختبر بعد دمج باتش الربط")
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
            setattr(row, field, ChartOfAccount.objects.get(company=company, code=new))
            row.save(update_fields=[field])
        return company

    def test_realized_fx_code_follows_the_link(self):
        company = self._company([("4710", "9471", "realized_fx_gain_account")])
        self.assertEqual(linked_account_code(company, "realized_fx_gain_account", "4710"), "9471")

    def test_unlinked_company_falls_back_to_the_standard_code(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        accounting_settings(company).__class__.objects.filter(company=company).update(realized_fx_gain_account=None)
        self.assertEqual(linked_account_code(company, "realized_fx_gain_account", "4710"), "4710")

    def test_fx_review_buckets_follow_the_link(self):
        """حركة على الحساب المربوط 9471 لازم تتحسب «محققة» لا «غير محققة»."""
        from reports.services import fx_reclass_review

        company = self._company([("4710", "9471", "realized_fx_gain_account")])
        branch = company.branches.filter(is_main=True).first()
        entry = JournalEntry.objects.create(
            company=company,
            branch=branch,
            entry_date=datetime.date.today(),
            description="فرق عملة محقق",
            source_type="fx_unrealized_reclass",
            source_id="",
        )
        JournalLine.objects.create(
            entry=entry, account=ChartOfAccount.objects.get(company=company, code="9471"), debit=0, credit=75
        )
        report = fx_reclass_review(company, datetime.date.today(), datetime.date.today())
        self.assertEqual(len(report["rows"]), 1, report)
        self.assertEqual(report["rows"][0]["realized_side"], "-75.00")

    def test_inventory_reconciliation_reads_the_linked_tree(self):
        from reports.services import inventory_book_value_reconciliation

        company = self._company([("1200", "9430", "inventory_account")])
        branch = company.branches.filter(is_main=True).first()
        entry = JournalEntry.objects.create(
            company=company, branch=branch, entry_date=datetime.date.today(), description="رصيد مخزون"
        )
        JournalLine.objects.create(
            entry=entry, account=ChartOfAccount.objects.get(company=company, code="9430"), debit=250, credit=0
        )
        report = inventory_book_value_reconciliation(company)
        self.assertTrue(any(row["gl_1200_balance"] == "250.00" for row in report["branches"]), report["branches"])

    def test_payroll_insurance_movement_reads_the_linked_account(self):
        from reports.services import _payroll_ledger_movement

        company = self._company([("2210", "9410", "insurance_payable_account")])
        branch = company.branches.filter(is_main=True).first()
        entry = JournalEntry.objects.create(
            company=company,
            branch=branch,
            entry_date=datetime.date.today(),
            description="ترحيل مرتب",
            source_type="payroll",
        )
        JournalLine.objects.create(
            entry=entry, account=ChartOfAccount.objects.get(company=company, code="9410"), debit=0, credit=90
        )
        movement = _payroll_ledger_movement(
            company,
            linked_account_code(company, "insurance_payable_account", "2210"),
            datetime.date.today(),
            datetime.date.today(),
        )
        self.assertEqual(str(movement), "90.00")
