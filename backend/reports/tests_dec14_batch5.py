"""مراجعة 14/12 — الدفعة 5: توزيع التدفق النقدي المختلط.

بند «100 نقدية توزَّع 52.63 تشغيلية و47.37 استثمارية»: التوزيع يتبع
مقابلات القيد نفسها (52.63 أصل ثابت + 47.37 مصروف) لا نسبة اعتباطية،
وهو سلوك موثَّق ومقصود، وشرط «افتتاحي + صافي = ختامي» يبقى محققًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from modules.tests import make_company
from reports.services import cash_flow
from treasury.models import TreasuryAccount


class MixedCashFlowSplitTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك التدفقات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.asset = get_account(self.company, "1400")
        self.expense = get_account(self.company, "5000")
        self.day = datetime.date(2026, 5, 10)

    def test_split_follows_the_entry_counterparts(self):
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="دفعة مختلطة: أصل + مصروف",
            lines=[
                {"account": self.bank.account, "debit": Decimal("0"), "credit": Decimal("100")},
                {"account": self.asset, "debit": Decimal("52.63"), "credit": Decimal("0")},
                {"account": self.expense, "debit": Decimal("47.37"), "credit": Decimal("0")},
            ],
            confirm_negative_treasury=True,
            branch=self.branch,
        )
        report = cash_flow(self.company, self.day, self.day)
        self.assertEqual(report["investing"]["outflows"], "52.63")
        self.assertEqual(report["operating"]["outflows"], "47.37")
        self.assertEqual(report["check_difference"], "0.00")


class TreasuryTransferAndMultiCashEntryTests(MixedCashFlowSplitTests):
    """تغطية إضافية: تحويل بين خزينتين، وقيد مركب يمسّ حسابين نقديين.

    التحويل بين خزينتين ليس تدفقًا خارجيًا (لا تشغيلية ولا استثمارية
    ولا تمويلية) — يُعرض في بند التحويلات وحده، وشرط «افتتاحي + صافي =
    ختامي» يبقى صفرًا. والقيد المركب الذي يمسّ حسابين نقديين يُوزَّع
    بمقابلاته: كل سطر نقدي بقيمته لا بمتوسط.
    """

    def _cash(self):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق التدفقات",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )

    def test_transfer_between_treasuries_is_not_an_external_flow(self):
        from treasury.services import post_treasury_transfer

        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        cash = self._cash()
        # التمويل في اليوم السابق: التقرير عن يوم التحويل وحده.
        post_treasury_transaction(
            company=self.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("1000"),
            transaction_date=self.day - datetime.timedelta(days=1),
            description="تمويل أولي للصندوق",
            created_by=self.user,
        )
        post_treasury_transfer(
            company=self.company,
            from_account=cash,
            to_account=self.bank,
            amount=Decimal("400"),
            transfer_date=self.day,
            description="تحويل للبنك",
            created_by=self.user,
        )
        report = cash_flow(self.company, self.day, self.day)
        self.assertEqual(report["operating"]["inflows"], "0.00")
        self.assertEqual(report["operating"]["outflows"], "0.00")
        self.assertEqual(report["investing"]["inflows"], "0.00")
        self.assertEqual(report["investing"]["outflows"], "0.00")
        self.assertEqual(report["financing"]["inflows"], "0.00")
        self.assertEqual(report["financing"]["outflows"], "0.00")
        self.assertEqual(report["transfers"]["inflows"], "400.00")
        self.assertEqual(report["transfers"]["outflows"], "400.00")
        self.assertEqual(report["transfers"]["net"], "0.00")
        self.assertEqual(report["check_difference"], "0.00")

    def test_compound_entry_touching_two_cash_accounts_splits_by_counterpart(self):
        cash = self._cash()
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="قبض بنكي وصرف نقدي في قيد واحد",
            lines=[
                {"account": self.bank.account, "debit": Decimal("300"), "credit": Decimal("0")},
                {"account": cash.account, "debit": Decimal("0"), "credit": Decimal("100")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("300")},
                {"account": self.expense, "debit": Decimal("100"), "credit": Decimal("0")},
            ],
            confirm_negative_treasury=True,
            branch=self.branch,
        )
        report = cash_flow(self.company, self.day, self.day)
        # البنك 300 تشغيلية داخلة، والصندوق 100 تشغيلية خارجة.
        self.assertEqual(report["operating"]["inflows"], "300.00")
        self.assertEqual(report["operating"]["outflows"], "100.00")
        self.assertEqual(report["operating"]["net"], "200.00")
        self.assertEqual(report["investing"]["inflows"], "0.00")
        self.assertEqual(report["investing"]["outflows"], "0.00")
        self.assertEqual(report["transfers"]["net"], "0.00")
        self.assertEqual(report["check_difference"], "0.00")
