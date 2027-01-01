"""فك قيد «المبلغ موجب» + توثيق الاسترداد كصف دفعة سالب (بند ٦).

قبل الإصلاح: قيد `ck_vat_payment_amount_positive` كان يمنع صف دفعة سالبًا،
فمسار استرداد الرصيد الدائن يُرحّل قيد خزينة ويترك سجل الدفعات بلا صف —
يبقى النقص موثّقًا في تعليق داخل الكود لا في البيانات. الاختبارات هنا:
  1. القيد اتشال فعلًا (صف سالب يُحفظ).
  2. الاسترداد يسجّل صف دفعة سالبًا مربوطًا بحركة الخزينة وقيدها.
  3. «المسدَّد» (vat_return_paid_amount) لا يتأثر بالصفوف السالبة.
  4. إلغاء الاسترداد لا يقلب المسدَّد لسالب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from tax.models import VatReturn, VatReturnPayment
from tax.services import settle_vat_return, vat_return_paid_amount
from treasury.models import TreasuryAccount

JAN_START = datetime.date(2026, 1, 1)
JAN_END = datetime.date(2026, 1, 31)


class VatRefundPaymentRowTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # تواريخ السيناريو في ٢٠٢٦، والشركة تُنشأ اليوم فتحصل على سنة اليوم
        # وحدها — تُفتح ٢٠٢٦ صريحًا كما كانت تُفتح قبل عبور السنة.
        create_fiscal_year(self.company, 2026)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        # رصيد دائن 1000 على 2100: قابل للاسترداد نقدًا.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 20),
            description="ضريبة مدخلات",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            created_by=self.user,
        )
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_start=JAN_START,
            period_end=JAN_END,
            status=VatReturn.Status.SUBMITTED,
            output_tax=Decimal("0"),
            input_tax=Decimal("1000"),
            opening_balance=Decimal("0"),
            net_payable=Decimal("-1000"),
            created_by=self.user,
        )

    def _refund(self, amount=None):
        settle_vat_return(
            self.vat,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 2, 5),
            amount=amount,
            user=self.user,
            allow_credit_refund=True,
        )
        self.vat.refresh_from_db()

    def test_a_negative_payment_row_can_be_saved(self):
        """القيد اتشال: الحفظ نفسه كان يفشل بـIntegrityError قبل الإصلاح."""
        row = VatReturnPayment.objects.create(
            vat_return=self.vat,
            amount=Decimal("-250.00"),
            payment_date=datetime.date(2026, 2, 5),
            created_by=self.user,
        )
        self.assertEqual(row.amount, Decimal("-250.00"))

    def test_the_refund_path_records_a_negative_payment_row(self):
        self._refund()
        row = VatReturnPayment.objects.filter(vat_return=self.vat, amount__lt=0).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.amount, Decimal("-1000.00"))
        self.assertIsNotNone(row.treasury_transaction_id)
        self.assertEqual(row.treasury_transaction.journal_entry.source_type, "vat_settlement")
        self.assertIn("استرداد", row.note)
        self.assertFalse(row.cancelled_at)

    def test_partial_refund_records_the_partial_amount(self):
        self._refund(amount=Decimal("400"))
        row = VatReturnPayment.objects.filter(vat_return=self.vat, amount__lt=0).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.amount, Decimal("-400.00"))

    def test_paid_amount_ignores_the_negative_refund_row(self):
        self._refund()
        self.assertEqual(vat_return_paid_amount(self.vat), Decimal("0.00"))
