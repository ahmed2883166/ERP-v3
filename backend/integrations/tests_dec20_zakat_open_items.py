"""بندا ١١ و١٢ من تقرير الضرائب: سداد زكاة قبل نهاية الفترة، وإقرارات متداخلة.

١١ — السداد كان يرفض التاريخ المستقبلي فقط؛ تاريخ قبل نهاية الفترة يجعل
2220 مدينًا قبل وجود الالتزام.
١٢ — اعتماد إقرار زكاة بفترة متداخلة مع إقرار معتمد/مسدد كان يضاعف
الاستحقاق على 2220.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat
from integrations.tests import make_company
from treasury.models import TreasuryAccount

PERIOD_START = datetime.date(2026, 1, 1)
PERIOD_END = datetime.date(2026, 11, 30)


class ZakatOpenItemsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.zakat = self._make_return(PERIOD_START, PERIOD_END)
        approve_zakat(self.zakat, user=self.approver)
        self.zakat.refresh_from_db()

    def _make_return(self, start, end, equity="40000"):
        obj = ZakatReturn.objects.create(
            company=self.company,
            period_start=start,
            period_end=end,
            equity=Decimal(equity),
            created_by=self.user,
        )
        compute_zakat(obj)
        obj.save()
        return obj

    def test_payment_before_period_end_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "قبل نهاية فترة الإقرار"):
            pay_zakat(
                self.zakat,
                treasury_account=self.bank,
                payment_date=datetime.date(2026, 6, 30),
                user=self.user,
            )

    def test_payment_on_period_end_is_accepted(self):
        paid = pay_zakat(
            self.zakat,
            treasury_account=self.bank,
            payment_date=PERIOD_END,
            user=self.user,
        )
        self.assertEqual(paid.status, ZakatReturn.Status.PAID)

    def test_overlapping_approved_return_is_rejected(self):
        overlapping = self._make_return(datetime.date(2026, 3, 1), datetime.date(2026, 10, 31))
        with self.assertRaisesMessage(ValueError, "فترة متداخلة"):
            approve_zakat(overlapping, user=self.approver)
        overlapping.refresh_from_db()
        self.assertEqual(overlapping.status, ZakatReturn.Status.DRAFT)

    def test_non_overlapping_return_is_accepted(self):
        create_fiscal_year(self.company, 2025)
        separate = self._make_return(datetime.date(2025, 1, 1), datetime.date(2025, 12, 31))
        approved = approve_zakat(separate, user=self.approver)
        self.assertEqual(approved.status, ZakatReturn.Status.APPROVED)
