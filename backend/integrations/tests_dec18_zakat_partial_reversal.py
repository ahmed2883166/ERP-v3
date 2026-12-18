"""عكس دفعة زكاة (١٨ ديسمبر ٢٠٢٦): الإقرار يتبع الدفعات الحيّة لا آخر قيد.

العيب المثبت: إقرار ١٠٠٠ سُدّد ٤٠٠ ثم ٦٠٠ → PAID، و`payment_entry` يحمل
قيد الـ٦٠٠. عكس قيد الـ٤٠٠ كان لا يجد الإقرار (البحث بـ`payment_entry`
وحده) فيبقى PAID ومسدَّده الفعلي ٦٠٠، وإعادة سداد الـ٤٠٠ تُرفض «اعتمد
الإقرار قبل السداد» — إقرار «مسدد» وباقيه ٤٠٠ بلا مسار إصلاح.

القاعدة بعد الإصلاح: القيد يُعرَف من وسمه (`zakat_payment` + رقم الإقرار)،
والحالة والمسدَّد يُشتقان من مجموع الدفعات الحيّة، و`payment_entry` يشير
لآخر دفعة قائمة أو يصير فارغًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, reverse_journal
from core.services import create_fiscal_year
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat, zakat_paid_total
from integrations.tests import make_company
from treasury.models import TreasuryAccount

PERIOD_START = datetime.date(2026, 1, 1)
PERIOD_END = datetime.date(2026, 11, 30)


class ZakatPaymentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.zakat = ZakatReturn.objects.create(
            company=self.company,
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            # 40,000 × 2.5% = 1,000 — نفس مثال العيب المبلَّغ عنه.
            equity=Decimal("40000"),
            created_by=self.user,
        )
        compute_zakat(self.zakat)
        self.zakat.save()
        approve_zakat(self.zakat, user=self.approver)
        self.zakat.refresh_from_db()
        # المبلغ محسوب من النسبة حسب أيام الفترة (354 يومًا للسنة الهجرية)،
        # فبناخد المبلغ الفعلي بدل ما نفترض 2.5% صريحة.
        self.total = self.zakat.amount
        # دفعتان جزئيتان نسبيتان من المبلغ الفعلي (40% ثم الباقي).
        self.p1 = (self.total * Decimal("0.4")).quantize(Decimal("0.01"))
        self.p2 = self.total - self.p1

    def _pay(self, amount, day):
        pay_zakat(
            self.zakat,
            self.bank,
            user=self.user,
            payment_date=datetime.date(2026, 12, day),
            amount=amount,
            confirm_negative_treasury=True,
        )
        self.zakat.refresh_from_db()
        return self.zakat.payment_entry

    def _reversed_by(self, entry):
        from accounting.models import JournalEntry

        return JournalEntry.objects.get(reversal_of=entry, status=JournalEntry.Status.POSTED)

    def test_reversing_first_partial_payment_reopens_the_return(self):
        first = self._pay(str(self.p1), 1)
        second = self._pay(str(self.p2), 2)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        self.assertEqual(self.zakat.payment_entry_id, second.pk)

        reverse_journal(first, created_by=self.user)

        self.zakat.refresh_from_db()
        self.assertEqual(zakat_paid_total(self.zakat), self.p2)
        # لم يبقَ مسددًا: باقيه 400 قائم.
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        # القيد المرجعي هو آخر دفعة قائمة لا قيد معكوس.
        self.assertEqual(self.zakat.payment_entry_id, second.pk)

        # إعادة سداد الباقي تمرّ وتُعيد الإقرار مسددًا.
        self._pay(str(self.p1), 3)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        self.assertEqual(zakat_paid_total(self.zakat), self.total)

    def test_reversing_last_payment_moves_reference_to_earlier_one(self):
        first = self._pay(str(self.p1), 1)
        second = self._pay(str(self.p2), 2)

        reverse_journal(second, created_by=self.user)

        self.zakat.refresh_from_db()
        self.assertEqual(zakat_paid_total(self.zakat), self.p1)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        self.assertEqual(self.zakat.payment_entry_id, first.pk)

    def test_reversing_every_payment_clears_the_reference(self):
        first = self._pay(str(self.p1), 1)
        second = self._pay(str(self.p2), 2)

        reverse_journal(first, created_by=self.user)
        reverse_journal(second, created_by=self.user)

        self.zakat.refresh_from_db()
        self.assertEqual(zakat_paid_total(self.zakat), Decimal("0.00"))
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        self.assertIsNone(self.zakat.payment_entry_id)
        self.assertEqual(self.zakat.amount, self.total)
        # الإقرار مفتوح كاملًا: السداد الكامل يمرّ من جديد.
        self._pay(str(self.total), 4)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)

    def test_undoing_the_reversal_restores_paid_status(self):
        first = self._pay(str(self.p1), 1)
        self._pay(str(self.p2), 2)
        reverse_journal(first, created_by=self.user)
        reversal = self._reversed_by(first)

        reverse_journal(reversal, created_by=self.user)

        self.zakat.refresh_from_db()
        self.assertEqual(zakat_paid_total(self.zakat), self.total)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        self.assertIsNotNone(self.zakat.payment_entry_id)

    def test_books_stay_balanced_after_reversal_and_repayment(self):
        from accounting.models import JournalEntry, JournalLine

        first = self._pay(str(self.p1), 1)
        self._pay(str(self.p2), 2)
        reverse_journal(first, created_by=self.user)
        self._pay(str(self.p1), 3)

        for entry in JournalEntry.objects.filter(company=self.company):
            totals = JournalLine.objects.filter(entry=entry).aggregate(debit=Sum("debit"), credit=Sum("credit"))
            self.assertEqual(totals["debit"] or Decimal("0"), totals["credit"] or Decimal("0"), entry.number)
        # 2220 (زكاة مستحقة) صفر بعد السداد الكامل، والبنك ناقص المبلغ الإجمالي.
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("100000.00") - self.total)

    # ————— مسار الإلغاء من شاشة الزكاة (١٨ ديسمبر، بعد مراجعة الرئيسية) —————
    def _cancel_api(self, txn, reason="دفعة بالخطأ"):
        body = {"treasury_transaction": txn.pk}
        if reason is not None:
            body["reason"] = reason
        return self.client.post(f"/api/integrations/zakat-returns/{self.zakat.pk}/cancel-payment/", body, format="json")

    def test_api_cancel_payment_reopens_and_repayment_passes(self):
        first = self._pay(str(self.p1), 1)
        self._pay(str(self.p2), 2)
        resp = self._cancel_api(first.treasury_transaction)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], ZakatReturn.Status.APPROVED)
        self.assertEqual(resp.data["paid_total"], str(self.p2))
        self.assertEqual(resp.data["remaining_amount"], str(self.p1))
        self.assertEqual(len(resp.data["payments"]), 2)
        self.assertTrue(resp.data["payments"][0]["is_cancelled"])
        self.assertFalse(resp.data["payments"][1]["is_cancelled"])

        # السداد من جديد يعدّي ويُغلق الإقرار.
        self._pay(str(self.p1), 3)
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)

    def test_api_cancel_payment_requires_reason(self):
        first = self._pay(str(self.total), 1)
        resp = self._cancel_api(first.treasury_transaction, reason=None)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب", str(resp.data))
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)

    def test_api_cancel_payment_rejects_a_foreign_movement(self):
        from accounting.services import get_account as _get_account
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        first = self._pay(str(self.total), 1)
        other = post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("50"),
            transaction_date=datetime.date(2026, 12, 5),
            description="صرف يدوي لا علاقة له بالزكاة",
            counterpart_account=_get_account(self.company, "5000"),
            created_by=self.user,
            confirm_negative_treasury=True,
            branch=self.branch,
        )
        resp = self._cancel_api(other)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ليست دفعة سداد", str(resp.data))
        # الدفعة الحقيقية لم تُمسّ.
        first.refresh_from_db()
        self.assertEqual(first.status, "POSTED")
