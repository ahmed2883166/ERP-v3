"""صف ٤٢ — حساب دليل واحد لخزينة واحدة: الحارس + تقرير البيانات القديمة.

القاعدة: الربط الثاني مرفوض برسالة واضحة (الحارس قائم في
`treasury.services.validate_treasury_account_links`). وما أُنشئ قبل الحارس
لا يُصلَح صامتًا: تقرير `treasury_duplicate_accounts` يسمّي الخزائن
المتكررة على الحساب نفسه.
"""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import TreasuryLinkError, validate_treasury_account_links


class OneTreasuryPerLedgerAccountTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.account = get_account(self.company, "1010")

    def _treasury(self, name):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=self.account,
        )

    def test_second_treasury_on_same_account_is_refused(self):
        self._treasury("بنك أول")
        with self.assertRaisesMessage(TreasuryLinkError, "مرتبط بخزينة"):
            validate_treasury_account_links(
                company=self.company, kind=TreasuryAccount.Kind.BANK, account=self.account, branch=self.branch
            )

    def test_report_names_legacy_duplicates(self):
        # بيانات قديمة أُنشئت خارج الحارس: الربط المزدوج قائم في القاعدة.
        self._treasury("بنك أول")
        self._treasury("بنك ثانٍ")
        out = StringIO()
        call_command("treasury_duplicate_accounts", stdout=out)
        text = out.getvalue()
        self.assertIn("بنك أول", text)
        self.assertIn("بنك ثانٍ", text)
        self.assertIn(self.account.code, text)

    def test_report_is_quiet_without_duplicates(self):
        self._treasury("بنك وحيد")
        out = StringIO()
        call_command("treasury_duplicate_accounts", stdout=out)
        self.assertIn("لا توجد", out.getvalue())
