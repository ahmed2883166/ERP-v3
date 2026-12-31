"""إقرار القيمة المضافة: عكس فاتورة بعد تقديم إقرار شهرها، وإقراران متتاليان قبل تسوية الأول.

السيناريو المنفَّذ من تقرير المراجعة (١٦ ديسمبر ٢٠٢٦)، بند حرج:

فاتورة بيع يناير ١٠٠٠ + ضريبة ١٤٠. أُنشئ إقرار يناير وقُدّم، ثم عُكست
الفاتورة. رصيد ٢١٠٠ أصبح صفرًا، لكن معاينة فبراير ومارس وديسمبر كانت
تعيد إظهار ١٤٠ افتتاحيًا وصافيًا — لأن قيد العكس (المؤرَّخ يوم العكس)
لا يدخل مخرجات شهر العكس، والرصيد الافتتاحي كان يقرأ ٢١٠٠ كله بما فيه
مستحق إقرار مقدَّم لم يُسوَّ بعد فيُعلن مرتين.

والثاني: مبيعات يناير ١٤٠ وفبراير ١٤٠، قُدّم الإقراران قبل تسوية يناير،
فصار إقرار فبراير تراكميًا (٢٨٠) وتسويته مرفوضة بحارس الرصيد.
"""

import calendar
import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from tax.services import (
    create_vat_return,
    settle_vat_return,
    submit_vat_return,
    vat_account_balance,
    vat_preview,
)
from tax.models import VatReturn
from tax.tests import VatReturnTests


def _month(year, month):
    return (
        datetime.date(year, month, 1),
        datetime.date(year, month, calendar.monthrange(year, month)[1]),
    )


class VatReversalAndConsecutiveReturnsTests(VatReturnTests):
    def setUp(self):
        super().setUp()
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
            created_by=self.user,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            created_by=self.user,
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)

    def _sales_invoice(self, invoice_date, unit_price, tax_rate="14", qty="1"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(invoice_date),
                "payment_method": "CREDIT",
                "lines": [
                    {"product": self.product.pk, "quantity": qty, "unit_price": unit_price, "tax_rate": tax_rate}
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _reverse(self, invoice_id, reason="عكس فاتورة بعد تقديم الإقرار — اختبار"):
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": reason}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _preview(self, period_start, period_end):
        return vat_preview(self.company, period_start, period_end)

    # ------------------------------------------------------------------
    # البند الأول: عكس فاتورة بعد تقديم إقرار شهرها
    # ------------------------------------------------------------------
    def test_reversal_after_filed_return_lands_in_the_reversal_month_only(self):
        jan_start, jan_end = _month(2026, 1)
        # فاتورة يناير: ١٠٠٠ + ضريبة ١٤٠ (١٠٠٠ × ١٤٪).
        invoice = self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        january_preview = self._preview(jan_start, jan_end)
        self.assertEqual(Decimal(january_preview["output_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(january_preview["net_payable"]), Decimal("140.00"))
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        self.assertEqual(january.net_payable, Decimal("140.00"))
        submit_vat_return(january, user=self.user)

        # العكس يقع اليوم (شهر اليوم) لا في يناير.
        self._reverse(invoice["id"])
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"), "٢١٠٠ صفر بعد العكس")

        # يناير نفسه (الفترة التي أُعلنت) يبقى كما أُعلن: ١٤٠ مخرجات.
        january_after = self._preview(jan_start, jan_end)
        self.assertEqual(Decimal(january_after["output_tax"]), Decimal("140.00"))

        # فبراير ومارس: لا يعيدان إظهار ١٤٠ المعلنة أصلًا.
        for year, month in ((2026, 2), (2026, 3)):
            start, end = _month(year, month)
            preview = self._preview(start, end)
            self.assertEqual(Decimal(preview["opening_balance"]), Decimal("0.00"), f"افتتاحي {month}/2026")
            self.assertEqual(Decimal(preview["output_tax"]), Decimal("0.00"), f"مخرجات {month}/2026")
            self.assertEqual(Decimal(preview["net_payable"]), Decimal("0.00"), f"صافي {month}/2026")

        # شهر العكس (شهر اليوم): ١٤٠ رصيد دائن يُخصم من مخرجات الشهر.
        dec_start, dec_end = _month(datetime.date.today().year, datetime.date.today().month)
        december = self._preview(dec_start, dec_end)
        self.assertEqual(Decimal(december["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(december["output_tax"]), Decimal("-140.00"))
        self.assertEqual(Decimal(december["net_payable"]), Decimal("-140.00"))
        self.assertEqual(Decimal(december["carry_forward"]), Decimal("140.00"))

    def test_reversal_after_settlement_keeps_the_credit_in_the_reversal_month(self):
        jan_start, jan_end = _month(2026, 1)
        invoice = self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        submit_vat_return(january, user=self.user)
        settle_vat_return(
            january,
            treasury_account=self.cash,
            settlement_date=jan_end,
            user=self.user,
        )
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        self._reverse(invoice["id"])
        # بعد السداد، العكس يترك ٢١٠٠ مدينًا ١٤٠: رصيد لنا.
        self.assertEqual(vat_account_balance(self.company), Decimal("-140.00"))
        dec_start, dec_end = _month(datetime.date.today().year, datetime.date.today().month)
        december = self._preview(dec_start, dec_end)
        self.assertEqual(Decimal(december["output_tax"]), Decimal("-140.00"))
        self.assertEqual(Decimal(december["net_payable"]), Decimal("-140.00"))

    def test_reversal_inside_the_same_month_nets_to_zero(self):
        # العكس يقع اليوم (شهر اليوم)، فالفترة التي تجمعه بالمستند هي شهر العكس.
        today = datetime.date.today()
        start, end = _month(today.year, today.month)
        invoice = self._sales_invoice(today, "1000.00")
        self._reverse(invoice["id"])
        december = self._preview(start, end)
        self.assertEqual(Decimal(december["output_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(december["net_payable"]), Decimal("0.00"))

    # ------------------------------------------------------------------
    # البند الثاني: إقراران متتاليان قبل تسوية الأول
    # ------------------------------------------------------------------
    def test_two_consecutive_returns_before_settling_the_first(self):
        jan_start, jan_end = _month(2026, 1)
        feb_start, feb_end = _month(2026, 2)
        self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        self._sales_invoice(feb_start + datetime.timedelta(days=4), "1000.00")

        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        self.assertEqual(january.net_payable, Decimal("140.00"))
        submit_vat_return(january, user=self.user)

        # يناير مقدَّم ولم يُسوَّ بعد — لا يدخل مستحقه في إقرار فبراير.
        february_preview = self._preview(feb_start, feb_end)
        self.assertEqual(Decimal(february_preview["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(february_preview["output_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(february_preview["net_payable"]), Decimal("140.00"))

        february = create_vat_return(self.company, feb_start, feb_end, user=self.user)
        self.assertEqual(february.net_payable, Decimal("140.00"))
        submit_vat_return(february, user=self.user)
        # ٢٨٠ في ٢١٠٠ مقابل إقرارين ١٤٠ + ١٤٠ — لا ٤٢٠.
        self.assertEqual(vat_account_balance(self.company), Decimal("280.00"))

        settle_vat_return(january, treasury_account=self.cash, settlement_date=feb_end, user=self.user)
        settle_vat_return(february, treasury_account=self.cash, settlement_date=feb_end, user=self.user)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))

    # ------------------------------------------------------------------
    # إقفال إقرار مقدَّم مقابل رصيد دائن — إجراء صريح بسبب مكتوب
    # ------------------------------------------------------------------
    def test_offset_action_closes_the_filed_return_without_cash(self):
        jan_start, jan_end = _month(2026, 1)
        invoice = self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        submit_vat_return(january, user=self.user)
        self._reverse(invoice["id"])
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        entries_before = JournalEntry.objects.count()

        # بلا سبب مكتوب: مرفوض.
        resp = self.client.post(f"/api/tax/vat-returns/{january.pk}/offset/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self.client.post(
            f"/api/tax/vat-returns/{january.pk}/offset/",
            {"reason": "الفاتورة عُكست بعد التقديم والرصيد صفر — الإقفال مقابل الرصيد الدائن"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        january.refresh_from_db()
        self.assertEqual(january.status, VatReturn.Status.OFFSET)
        self.assertIn("عُكست", january.offset_reason)
        self.assertIsNotNone(january.offset_settled_at)
        # بلا حركة نقدية وبلا قيد: الدفتر صافٍ أصلًا.
        self.assertIsNone(january.settlement_entry_id)
        self.assertEqual(JournalEntry.objects.count(), entries_before)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        # لا يقبل الإقفال مرتين.
        again = self.client.post(f"/api/tax/vat-returns/{january.pk}/offset/", {"reason": "مرة ثانية"}, format="json")
        self.assertEqual(again.status_code, 400, again.content)

    def test_offset_stays_filed_and_does_not_block_next_month(self):
        jan_start, jan_end = _month(2026, 1)
        feb_start, feb_end = _month(2026, 2)
        invoice = self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        self.assertEqual(january.net_payable, Decimal("140.00"))
        submit_vat_return(january, user=self.user)
        self._reverse(invoice["id"])
        offset = self.client.post(
            f"/api/tax/vat-returns/{january.pk}/offset/", {"reason": "عكس الفاتورة"}, format="json"
        )
        self.assertEqual(offset.status_code, 200, offset.content)
        self.assertEqual(vat_account_balance(self.company), Decimal("0.00"))
        february = create_vat_return(self.company, feb_start, feb_end, user=self.user)
        response = self.client.post(f"/api/tax/vat-returns/{february.pk}/submit/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        february.refresh_from_db()
        self.assertEqual(february.net_payable, Decimal("0.00"))

    def test_offset_does_not_reopen_the_original_posting_period(self):
        from django.core.exceptions import ValidationError

        from tax.services import assert_period_not_filed

        start, end = _month(2026, 1)
        invoice = self._sales_invoice(start + datetime.timedelta(days=4), "1000.00")
        vat = create_vat_return(self.company, start, end, user=self.user)
        submit_vat_return(vat, user=self.user)
        self._reverse(invoice["id"])
        response = self.client.post(f"/api/tax/vat-returns/{vat.pk}/offset/", {"reason": "عكس الفاتورة"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        with self.assertRaises(ValidationError):
            assert_period_not_filed(self.company, end)

    def test_offset_refused_when_the_balance_covers_the_amount(self):
        jan_start, jan_end = _month(2026, 1)
        self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        submit_vat_return(january, user=self.user)
        # 2100 يحمل 140 فعلًا: التسوية نقدًا لا إقفالًا.
        resp = self.client.post(f"/api/tax/vat-returns/{january.pk}/offset/", {"reason": "محاولة"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    # ------------------------------------------------------------------
    # ترتيب التقديم: لا إقرار شهر قبل الشهر السابق
    # ------------------------------------------------------------------
    def test_later_month_cannot_be_submitted_before_the_earlier_one(self):
        jan_start, jan_end = _month(2026, 1)
        feb_start, feb_end = _month(2026, 2)
        self._sales_invoice(jan_start + datetime.timedelta(days=4), "1000.00")
        self._sales_invoice(feb_start + datetime.timedelta(days=4), "1000.00")
        february = create_vat_return(self.company, feb_start, feb_end, user=self.user)
        with self.assertRaisesMessage(ValueError, "2026-01"):
            submit_vat_return(february, user=self.user)
        january = create_vat_return(self.company, jan_start, jan_end, user=self.user)
        submit_vat_return(january, user=self.user)
        submit_vat_return(february, user=self.user)
        self.assertEqual(february.status, VatReturn.Status.SUBMITTED)
