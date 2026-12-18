"""إلغاء دفعة تسوية خصم المنبع (١٨ ديسمبر ٢٠٢٦).

العيب المثبت: مستند تسوية ٣٠ سُدّد كاملًا → PAID و2130 صفر. عكس قيد
السداد من دفتر اليومية كان يردّ 2130 إلى ٣٠ ويترك المستند PAID بمسدَّد
٣٠، ولا مسار لإعادة السداد ولا لإلغاء الدفعة أصلًا في شاشة التسوية —
فينفصل المستند عن الأستاذ.

القاعدة بعد الإصلاح: الدفعة تُلغى من شاشة التسوية وحدها؛ الإلغاء يعكس
حركة الخزينة وقيدها معًا، ويوسم الصف ملغى بالسبب ومَن ألغاه، ويعيد
اشتقاق المسدَّد والحالة من الدفعات الحيّة. وعكس قيد السداد من اليومية
مرفوض ويُوجَّه للشاشة.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, reverse_journal
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from tax.models import WhtSettlement
from tax.services import (
    cancel_wht_settlement_payment,
    create_wht_settlement,
    pay_wht_settlement,
    wht_account_balance,
)
from tax.tests import make_company
from treasury.models import TreasuryAccount


class WhtCancelPaymentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.month_start = self.today.replace(day=1)
        self.month_end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="WHT-C1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        supplier = create_supplier_with_opening(company=self.company, name="مورّد أ", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-WHT-C1",
            invoice_date=self.today,
            wht_rate=Decimal("3"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(self.settlement.total_withheld, Decimal("30.00"))

    def _pay(self, amount):
        pay_wht_settlement(
            self.settlement,
            amount=amount,
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.settlement.refresh_from_db()
        return self.settlement.payments.order_by("-pk").first()

    def test_cancel_full_payment_restores_document_and_ledger(self):
        payment = self._pay("30")
        self.assertEqual(self.settlement.status, WhtSettlement.Status.PAID)
        self.assertEqual(wht_account_balance(self.company), Decimal("0.00"))

        cancel_wht_settlement_payment(payment, reason="سُددت على مستند الشهر الخطأ", user=self.user)

        self.settlement.refresh_from_db()
        self.cash.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(self.settlement.paid_amount, Decimal("0.00"))
        self.assertEqual(self.settlement.status, WhtSettlement.Status.DRAFT)
        self.assertIsNone(self.settlement.settled_at)
        self.assertEqual(self.settlement.remaining_amount, Decimal("30.00"))
        # الدفتر رجع مع المستند: 2130 = 30 والخزينة رجعت كاملة.
        self.assertEqual(wht_account_balance(self.company), Decimal("30.00"))
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        # الصف باقٍ للأثر: ملغى بالسبب والقيد العكسي.
        self.assertTrue(payment.is_cancelled)
        self.assertEqual(payment.cancel_reason, "سُددت على مستند الشهر الخطأ")
        self.assertIsNotNone(payment.reversal_entry_id)

    def test_cancel_partial_payment_leaves_remaining_equal_to_ledger(self):
        payment = self._pay("10")
        self.assertEqual(self.settlement.status, WhtSettlement.Status.PARTIAL)

        cancel_wht_settlement_payment(payment, reason="مبلغ خاطئ", user=self.user)

        self.settlement.refresh_from_db()
        self.assertEqual(self.settlement.paid_amount, Decimal("0.00"))
        self.assertEqual(self.settlement.status, WhtSettlement.Status.DRAFT)
        self.assertEqual(self.settlement.remaining_amount, wht_account_balance(self.company))

    def test_cancel_requires_reason_and_refuses_twice(self):
        payment = self._pay("30")
        with self.assertRaises(ValueError):
            cancel_wht_settlement_payment(payment, reason="   ", user=self.user)
        cancel_wht_settlement_payment(payment, reason="تصحيح", user=self.user)
        with self.assertRaises(ValueError):
            cancel_wht_settlement_payment(payment, reason="تصحيح", user=self.user)

    def test_cancel_does_not_touch_a_second_live_payment(self):
        first = self._pay("10")
        self._pay("20")
        self.assertEqual(self.settlement.status, WhtSettlement.Status.PAID)

        cancel_wht_settlement_payment(first, reason="دفعة مكررة", user=self.user)

        self.settlement.refresh_from_db()
        self.assertEqual(self.settlement.paid_amount, Decimal("20.00"))
        self.assertEqual(self.settlement.status, WhtSettlement.Status.PARTIAL)
        self.assertEqual(self.settlement.remaining_amount, Decimal("10.00"))
        self.assertEqual(wht_account_balance(self.company), Decimal("10.00"))

    def test_journal_reversal_of_settlement_entry_is_refused(self):
        payment = self._pay("30")
        entry = payment.treasury_transaction.journal_entry
        with self.assertRaises(ValueError) as ctx:
            reverse_journal(entry, created_by=self.user)
        self.assertIn("شاشة تسوية خصم المنبع", str(ctx.exception))
        # لم يتغيّر شيء: المستند مسدد والدفتر صفر.
        self.settlement.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(self.settlement.status, WhtSettlement.Status.PAID)
        self.assertEqual(entry.status, "POSTED")
        self.assertEqual(wht_account_balance(self.company), Decimal("0.00"))

    def test_api_cancel_payment_then_repay(self):
        payment = self._pay("30")
        resp = self.client.post(
            f"/api/tax/wht-settlements/{self.settlement.pk}/cancel-payment/",
            {"payment_id": payment.pk, "reason": "سداد بالخطأ"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(resp.data["paid_amount"], "0.00")
        self.assertEqual(resp.data["remaining_amount"], "30.00")
        self.assertTrue(resp.data["payments"][0]["is_cancelled"])
        self.assertEqual(resp.data["payments"][0]["cancel_reason"], "سداد بالخطأ")

        # إعادة السداد بعد الإلغاء تمرّ (كانت مستحيلة: المستند بقي PAID).
        resp = self.client.post(
            f"/api/tax/wht-settlements/{self.settlement.pk}/pay/",
            {
                "amount": "30",
                "treasury_account": self.cash.pk,
                "payment_date": str(self.today),
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "PAID")
        self.assertEqual(wht_account_balance(self.company), Decimal("0.00"))

    def test_api_cancel_without_reason_returns_400(self):
        payment = self._pay("30")
        resp = self.client.post(
            f"/api/tax/wht-settlements/{self.settlement.pk}/cancel-payment/",
            {"payment_id": payment.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب", str(resp.data))
