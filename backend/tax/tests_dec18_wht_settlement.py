"""مستند تسوية خصم المنبع (١٨ ديسمبر ٢٠٢٦): لقطة الفترة + السداد على 2130.

الشرط الحاكم: **كل رقم في المستند يطابق الدفتر** — إجمالي المخصوم =
رصيد 2130 المسجل من الفواتير المرحّلة، والمتبقي = رصيد 2130 بعد السداد.
"""

import calendar
import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from tax.models import WhtSettlement
from tax.services import (
    create_wht_settlement,
    pay_wht_settlement,
    wht_account_balance,
)
from tax.tests import make_company
from treasury.models import TreasuryAccount


class WhtSettlementTests(TestCase):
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
            sku="WHT-1",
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

    def _post_purchase(self, supplier_name="مورّد أ", base="1000", wht_rate="3"):
        supplier = create_supplier_with_opening(company=self.company, name=supplier_name, opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PI-{supplier_name}-{base}",
            invoice_date=self.today,
            wht_rate=Decimal(wht_rate),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(base),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _assert_balanced(self):
        for entry in JournalEntry.objects.filter(company=self.company):
            totals = JournalLine.objects.filter(entry=entry).aggregate(debit=Sum("debit"), credit=Sum("credit"))
            self.assertEqual(totals["debit"] or Decimal("0"), totals["credit"] or Decimal("0"), entry.number)

    # ————— اللقطة —————
    def test_snapshot_matches_ledger(self):
        inv_a = self._post_purchase("مورّد أ", "1000", "3")  # مخصوم 30
        self._post_purchase("مورّد ب", "2000", "5")  # مخصوم 100
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        ledger = wht_account_balance(self.company)
        self.assertEqual(settlement.total_withheld, Decimal("130.00"))
        self.assertEqual(settlement.total_withheld, ledger)
        self.assertEqual(settlement.ledger_balance, ledger)
        self.assertEqual(settlement.lines.count(), 2)
        self.assertEqual(settlement.remaining_amount, Decimal("130.00"))
        self.assertEqual(settlement.status, WhtSettlement.Status.DRAFT)
        line_a = settlement.lines.get(supplier=inv_a.supplier)
        self.assertEqual(line_a.wht_amount, inv_a.wht_amount)
        self.assertEqual(line_a.documents[0]["number"], inv_a.number)
        self.assertEqual(line_a.documents[0]["date"], str(self.today))
        self.assertEqual(Decimal(line_a.documents[0]["wht"]), inv_a.wht_amount)
        self.assertEqual(sum((line.wht_amount for line in settlement.lines.all()), Decimal("0")), ledger)
        self._assert_balanced()

    def test_duplicate_period_rejected(self):
        self._post_purchase()
        create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        with self.assertRaises(ValueError):
            create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)

    def test_period_without_withholding_rejected(self):
        # فاتورة بلا خصم منبع: لا شيء يُسوّى.
        supplier = create_supplier_with_opening(company=self.company, name="بلا خصم", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-NO-WHT",
            invoice_date=self.today,
            wht_rate=Decimal("0"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        with self.assertRaises(ValueError):
            create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)

    # ————— السداد —————
    def test_full_payment_clears_2130(self):
        self._post_purchase("مورّد أ", "1000", "3")
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        pay_wht_settlement(
            settlement,
            amount="30",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        settlement.refresh_from_db()
        self.assertEqual(settlement.paid_amount, Decimal("30.00"))
        self.assertEqual(settlement.remaining_amount, Decimal("0.00"))
        self.assertEqual(settlement.status, WhtSettlement.Status.PAID)
        self.assertIsNotNone(settlement.settled_at)
        self.assertEqual(wht_account_balance(self.company), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("99970.00"))
        self._assert_balanced()

    def test_partial_payment_keeps_remaining_equal_to_ledger(self):
        self._post_purchase("مورّد أ", "1000", "3")
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        pay_wht_settlement(
            settlement,
            amount="10",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, WhtSettlement.Status.PARTIAL)
        self.assertEqual(settlement.remaining_amount, Decimal("20.00"))
        # المتبقي في المستند = المتبقي في الدفتر.
        self.assertEqual(settlement.remaining_amount, wht_account_balance(self.company))
        self._assert_balanced()

    def test_overpayment_beyond_withheld_rejected(self):
        self._post_purchase("مورّد أ", "1000", "3")
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        with self.assertRaises(ValueError):
            pay_wht_settlement(
                settlement,
                amount="30.01",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )
        settlement.refresh_from_db()
        self.assertEqual(settlement.paid_amount, Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))

    def test_payment_beyond_ledger_balance_rejected(self):
        """الدفتر أقل من المستند (فاتورة عُكست بعد اللقطة): لا يُدفع أكثر من المسجل."""
        invoice = self._post_purchase("مورّد أ", "1000", "3")
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        # عكس الفاتورة يخرج خصمها من 2130 — المستند يبقى دليله التاريخي.
        from purchasing.services import reverse_purchase_invoice

        reverse_purchase_invoice(invoice, user=self.user)
        self.assertEqual(wht_account_balance(self.company), Decimal("0.00"))
        with self.assertRaises(ValueError):
            pay_wht_settlement(
                settlement,
                amount="30",
                treasury_account=self.cash,
                payment_date=self.today,
                user=self.user,
                confirm_negative_treasury=True,
            )

    # ————— الواجهة —————
    def test_api_create_and_pay(self):
        self._post_purchase("مورّد أ", "1000", "3")
        resp = self.client.post(
            "/api/tax/wht-settlements/",
            {"period_start": str(self.month_start), "period_end": str(self.month_end), "notes": "تسوية الشهر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total_withheld"], "30.00")
        settlement_id = resp.data["id"]
        resp = self.client.post(
            f"/api/tax/wht-settlements/{settlement_id}/pay/",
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
        self.assertEqual(resp.data["remaining_amount"], "0.00")
        self.assertEqual(resp.data["payments"][0]["entry_number"] is not None, True)

    def test_api_duplicate_period_returns_400(self):
        self._post_purchase("مورّد أ", "1000", "3")
        body = {"period_start": str(self.month_start), "period_end": str(self.month_end)}
        self.assertEqual(self.client.post("/api/tax/wht-settlements/", body, format="json").status_code, 201)
        self.assertEqual(self.client.post("/api/tax/wht-settlements/", body, format="json").status_code, 400)

    def test_api_delete_blocked_after_payment(self):
        self._post_purchase("مورّد أ", "1000", "3")
        settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)
        pay_wht_settlement(
            settlement,
            amount="30",
            treasury_account=self.cash,
            payment_date=self.today,
            user=self.user,
            confirm_negative_treasury=True,
        )
        resp = self.client.delete(f"/api/tax/wht-settlements/{settlement.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(WhtSettlement.objects.filter(pk=settlement.pk).exists())
