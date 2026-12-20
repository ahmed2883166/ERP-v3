"""٥٨ — موانع الإقفال: مطابقة البنك وإعادة تقييم فروق العملة.

`pre_close_check` كان يفحص المستندات المعلّقة وحدها، فشركة تقفل السنة
وحساب بنكها غير مطابق (فرق لا مسار لتسويته بعد الإقفال) وحساب عملتها
أجنبية بلا إعادة تقييم (سعر صرف قديم مثبَّت على رصيد قائم) تمرّ بلا مانع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from reconciliation.models import BankReconciliation
from treasury.models import TreasuryAccount, TreasuryFxRevaluationAdjustment

from assets.tests_methods import make_company

D = Decimal
YEAR = 2026


def blocker_kinds(company, fiscal_year):
    return {b["kind"] for b in pre_close_check(company, fiscal_year)}


class PreCloseBankAndFxBlockersTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, YEAR)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def test_bank_account_without_a_completed_reconciliation_blocks_the_close(self):
        self.assertIn("bank_reconciliation", blocker_kinds(self.company, self.fy))

        BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=YEAR,
            month=12,
            statement_balance=D("0"),
            status=BankReconciliation.Status.COMPLETED,
        )
        self.assertNotIn("bank_reconciliation", blocker_kinds(self.company, self.fy))

    def test_draft_reconciliation_does_not_clear_the_blocker(self):
        BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=YEAR,
            month=12,
            statement_balance=D("0"),
            status=BankReconciliation.Status.DRAFT,
        )
        self.assertIn("bank_reconciliation", blocker_kinds(self.company, self.fy))

    def test_foreign_currency_account_without_revaluation_blocks_the_close(self):
        from core.models import Currency

        foreign = Currency.objects.exclude(pk=self.company.currency_id).first()
        if foreign is None:
            foreign = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        usd = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الدولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=foreign,
            current_balance=D("10000"),
        )
        self.assertIn("fx_revaluation", blocker_kinds(self.company, self.fy))

        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, 12, 31),
            description="إعادة تقييم فروق العملة",
            lines=[
                {"account": "1010", "debit": D("500"), "credit": D("0")},
                {"account": "4720", "debit": D("0"), "credit": D("500")},
            ],
            source_type="fx_revaluation",
            source_id=str(usd.pk),
            created_by=self.user,
            branch=self.branch,
        )
        TreasuryFxRevaluationAdjustment.objects.create(entry=entry, treasury_account=usd, amount=D("500"))
        self.assertNotIn("fx_revaluation", blocker_kinds(self.company, self.fy))
