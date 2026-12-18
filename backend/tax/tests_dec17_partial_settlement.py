"""بند إضافي (١) — تسوية جزئية لإقرار القيمة المضافة.

رصيد 2100 = 1,000 وصافي الإقرار 14,000: التسوية النقدية كانت ترفض (المتاح
أقل من المستحق) والإقفال OFFSET يرفض (المتاح أكبر من صفر)، فيبقى الإقرار
SUBMITTED للأبد بلا مسار. الجزئية تسدّد 1,000 ويبقى 13,000 مستحقًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from tax.models import VatReturn
from tax.services import settle_vat_return, vat_settled_total
from treasury.models import TreasuryAccount

TODAY = datetime.date.today()


class PartialVatSettlementTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        # فترة إقرار منتهية (الشهر السابق) وتسوية في الشهر الحالي المفتوح.
        self.end = TODAY.replace(day=1) - datetime.timedelta(days=1)
        self.start = self.end.replace(day=1)
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_start=self.start,
            period_end=self.end,
            status=VatReturn.Status.SUBMITTED,
            output_tax=Decimal("14000"),
            input_tax=Decimal("0"),
            opening_balance=Decimal("0"),
            net_payable=Decimal("14000"),
            created_by=self.user,
        )

    def _credit_tax_account(self, amount, day):
        post_journal(
            company=self.company,
            entry_date=day,
            description="رصيد ضريبة متاح",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
        )

    def test_partial_settlement_pays_available_and_keeps_the_rest(self):
        self._credit_tax_account(Decimal("1000"), TODAY)
        vat = settle_vat_return(
            self.vat,
            treasury_account=self.cash,
            settlement_date=TODAY,
            amount=Decimal("1000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertEqual(vat_settled_total(vat), Decimal("1000"))
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.cash.pk).current_balance, Decimal("99000"))
        # الباقي 13,000 مستحق: يُسدَّد بعد توفير الرصيد.
        self._credit_tax_account(Decimal("13000"), TODAY)
        vat = settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=TODAY,
            amount=Decimal("13000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertEqual(vat_settled_total(vat), Decimal("14000"))

    def test_settlement_above_available_is_still_refused(self):
        self._credit_tax_account(Decimal("1000"), TODAY)
        with self.assertRaisesMessage(ValueError, "لا يغطي"):
            settle_vat_return(
                self.vat,
                treasury_account=self.cash,
                settlement_date=TODAY,
                amount=Decimal("14000"),
                user=self.user,
                confirm_negative_treasury=True,
            )
