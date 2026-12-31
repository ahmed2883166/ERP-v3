"""ذمم شركات التأمين (1120): من ربط إعدادات المحاسبة لا من كود محفور.

شجرة الشركة هنا بأكواد مختلفة (1120 ← 9420). الفاتورة الطبية والتحصيل
ورصيد المخصص وشيك التأمين يجب أن يقرأوا الحساب المربوط، وألا يُنشأ 1120.
"""

import datetime

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import accounting_settings, insurance_receivable_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


class InsuranceReceivableAccountLinkTests(TestCase):
    def _company(self, rename=True, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        if rename:
            ChartOfAccount.objects.filter(company=company, code="1120").update(code="9420")
        row = accounting_settings(company)
        if link:
            row.insurance_receivable_account = ChartOfAccount.objects.get(company=company, code="9420")
            row.save(update_fields=["insurance_receivable_account"])
        return company

    def test_linked_account_wins_over_default_code(self):
        company = self._company()
        self.assertEqual(insurance_receivable_account(company).code, "9420")

    def test_missing_link_and_missing_code_refuses_without_creating(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            insurance_receivable_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1120").exists())

    def test_medical_accounts_use_linked_account_and_create_nothing(self):
        from medical.services import _accounts

        company = self._company()
        self.assertEqual(_accounts(company)["insurance_receivable"].code, "9420")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1120").exists())

    def test_insurance_receivable_balance_reads_the_linked_account(self):
        from medical.services import insurance_receivable_open

        company = self._company()
        linked = ChartOfAccount.objects.get(company=company, code="9420")
        entry = JournalEntry.objects.create(
            company=company,
            branch=company.branches.filter(is_main=True).first(),
            entry_date=datetime.date.today(),
            description="فاتورة طبية — حصة تأمين",
        )
        JournalLine.objects.create(entry=entry, account=linked, debit=400, credit=0)
        self.assertEqual(str(insurance_receivable_open(company, datetime.date.today())), "400.00")

    def test_insurance_cheque_settlement_uses_linked_account(self):
        from cheques.post_dated import settlement_account

        class _Cheque:
            party_type = "INSURANCE"

            def __init__(self, company):
                self.company = company

        company = self._company()
        self.assertEqual(settlement_account(_Cheque(company)).code, "9420")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1120").exists())
