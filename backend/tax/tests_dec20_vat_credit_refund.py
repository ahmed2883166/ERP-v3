"""بند ٣ من تقرير الضرائب: استرداد الرصيد الدائن لإقرار القيمة المضافة.

العيب: فرع الرصيد الدائن في settle_vat_return كان يتجاهل المبلغ المطلوب
(يسترد الرصيد كله دائمًا)، ولا يسجّل صف استرداد، ويترك الإقرار SUBMITTED
بلا مبلغ ولا تاريخ ولا حالة إقفال — فلا يُعرف من الدفاتر أُعيد النقد أم لا.

القاعدة بعد الإصلاح: الاسترداد حركة نقدية صريحة تُسجَّل صفًا بتاريخها
ومبلغها، والاسترداد الجزئي مسموح ويترك الباقي على الإقرار، والحالة REFUND
عند استرداد الرصيد الدائن كاملًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from tax.models import VatReturn
from tax.services import settle_vat_return, vat_account_balance
from treasury.models import TreasuryAccount

JAN_START = datetime.date(2026, 1, 1)
JAN_END = datetime.date(2026, 1, 31)


class VatCreditRefundTests(TestCase):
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
        # رصيد دائن 1000: مدين 2100 يقابله مدين نقدية (ضريبة مدخلات أكبر
        # من المخرجات) — الرصيد المتاح للاسترداد.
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

    def _refunds(self):
        # استيراد متأخر: غياب النموذج على الكود القديم يظهر كفشل سلوكي
        # في التست لا كخطأ استيراد يحجب بقية الملف.
        from tax.models import VatReturnRefund

        return VatReturnRefund.objects.filter(vat_return=self.vat)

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
        return self.vat

    def test_full_refund_records_row_and_marks_return_refunded(self):
        self._refund()
        self.assertEqual(self.vat.status, VatReturn.Status.REFUND)
        self.assertEqual(self.vat.settlement_entry_id is not None, True)
        refunds = self._refunds()
        self.assertEqual(refunds.count(), 1)
        refund = refunds.get()
        self.assertEqual(refund.amount, Decimal("1000.00"))
        self.assertEqual(refund.refund_date, datetime.date(2026, 2, 5))
        self.assertEqual(refund.treasury_transaction.amount, Decimal("1000.00"))
        # النقد دخل والرصيد الدائن في 2100 انقفل.
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("1000.00"))

    def test_partial_refund_amount_is_respected(self):
        self._refund(amount=Decimal("400"))
        self.assertEqual(self.vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(self.vat.settlement_entry_id, None)
        refund = self._refunds().get()
        self.assertEqual(refund.amount, Decimal("400.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("400.00"))
        # الباقي 600 قابل للاسترداد بعدها.
        self._refund(amount=Decimal("600"))
        self.assertEqual(self.vat.status, VatReturn.Status.REFUND)
        self.assertEqual(
            sum(r.amount for r in self._refunds()),
            Decimal("1000.00"),
        )

    def test_settle_response_exposes_the_refund_row(self):
        """شاشة الاسترداد تقرأ الصف من رد الـAPI نفسه (تفاصيل الاسترداد)."""
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            f"/api/tax/vat-returns/{self.vat.pk}/settle/",
            {
                "treasury_account": self.cash.pk,
                "settlement_date": "2026-02-05",
                "allow_credit_refund": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], VatReturn.Status.REFUND)
        self.assertEqual(resp.data["payment_status"], "REFUND")
        self.assertEqual(len(resp.data["refunds"]), 1)
        refund = resp.data["refunds"][0]
        self.assertEqual(refund["amount"], "1000.00")
        self.assertEqual(refund["refund_date"], "2026-02-05")
        self.assertTrue(refund["entry_number"])
        self.assertFalse(refund["is_cancelled"])

    def test_refund_above_credit_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي للاسترداد"):
            self._refund(amount=Decimal("1500"))
        self.assertEqual(self._refunds().count(), 0)
