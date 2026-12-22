"""إقفال متبقي إقرار بعد سداد جزئي وعكس فاتورة — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #٧: إقرار بصافي 1,000 ← سداد نقدي 400 ← عكس فاتورة
ضريبتها 600 (رصيد 2100 صار صفرًا). السداد النقدي يرفض لأن المتاح 0، والمقاصة
كانت ترفض لأن `paid_so_far > 0` — فيبقى الإقرار SUBMITTED بلا مسار إقفال
نظامي إلا بإلغاء سداد وقع فعلًا.

القرار: المقاصة تقفل **المتبقي** (صافي الإقرار − المسدَّد نقدًا) وتترك
الدفعات النقدية كما هي في السجل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from tax.models import VatReturn, VatReturnPayment
from tax.services import settle_vat_return_by_offset, vat_account_balance, vat_return_paid_amount
from tax.tests import make_company
from treasury.models import TreasuryAccount

NOV_START = datetime.date(2026, 11, 1)
NOV_END = datetime.date(2026, 11, 30)


class OffsetAfterPartialPaymentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        # التزام الإقرار على 2100 ثم عكس الفاتورة الذي يصفّره.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 20),
            description="ضريبة مخرجات الإقرار",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            created_by=self.user,
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 25),
            description="عكس فاتورة ضريبتها 600",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            created_by=self.user,
        )
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_key="2026-11",
            period_start=NOV_START,
            period_end=NOV_END,
            net_payable=Decimal("1000.00"),
            status=VatReturn.Status.SUBMITTED,
        )
        VatReturnPayment.objects.create(
            vat_return=self.vat,
            amount=Decimal("400.00"),
            payment_date=datetime.date(2026, 11, 28),
            treasury_account=self.cash,
            created_by=self.user,
        )

    def test_remaining_amount_can_be_closed_by_offset(self):
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.assertEqual(vat_return_paid_amount(self.vat), Decimal("400.00"))

        settle_vat_return_by_offset(self.vat, reason="عُكست فاتورة بعد سداد جزئي", user=self.user)

        self.vat.refresh_from_db()
        self.assertEqual(self.vat.status, VatReturn.Status.OFFSET)
        self.assertEqual(vat_return_paid_amount(self.vat), Decimal("1000.00"))
        offset_payment = VatReturnPayment.objects.get(
            vat_return=self.vat, treasury_account__isnull=True, cancelled_at__isnull=True
        )
        self.assertEqual(offset_payment.amount, Decimal("600.00"))
        self.assertIn("المتبقي بعد سداد نقدي", offset_payment.note)
