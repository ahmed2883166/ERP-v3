"""دفعات مقدمة للموردين: أصل 1190 يُستهلك على فاتورة الشراء."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, SupplierAdvance
from purchasing.services import (
    create_supplier_advance,
    purchase_invoice_payment_map,
    reverse_purchase_invoice,
    reverse_supplier_advance,
    supplier_outstanding,
)
from purchasing.tests import make_company
from reports.services import partner_statement
from retail.models import Product
from treasury.models import TreasuryAccount


class SupplierAdvanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد مقدم", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
            opening_balance=Decimal("20000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        agg = JournalLine.objects.filter(entry__company=self.company, account__code=code).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _advance(self, amount="5000"):
        return create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=self.today,
            user=self.user,
        )

    def _post_invoice(self, quantity):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": str(quantity), "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def test_advance_is_asset_1190_not_negative_payable(self):
        advance = self._advance()
        self.assertEqual(advance.status, SupplierAdvance.Status.OPEN)
        self.assertEqual(self._gl("1190"), Decimal("5000"))
        self.assertEqual(self._gl("1000"), Decimal("-5000"))
        self.assertEqual(self._gl("2000"), Decimal("0"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0"))
        stmt = partner_statement(self.company, "supplier", self.supplier, self.today, self.today)
        self.assertEqual(stmt["closing_balance"], "0.00")
        self.assertEqual(stmt["advance_closing_balance"], "5000.00")
        self.assertEqual(stmt["advance_lines"][0]["doc_type"], "دفعة مقدمة للمورّد")

    def test_partial_consumption_then_invoice_reversal_restores_advance(self):
        advance = self._advance("5000")
        invoice = self._post_invoice(60)  # 3,000
        advance.refresh_from_db()
        self.assertEqual(advance.status, SupplierAdvance.Status.PARTIALLY_CONSUMED)
        self.assertEqual(advance.consumed_amount, Decimal("3000"))
        self.assertEqual(advance.remaining_amount, Decimal("2000"))
        self.assertEqual(self._gl("1190"), Decimal("2000"))
        self.assertEqual(self._gl("2000"), Decimal("0"))
        status = purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(status["payment_status"], "paid")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0"))
        stmt = partner_statement(self.company, "supplier", self.supplier, self.today, self.today)
        self.assertEqual(stmt["closing_balance"], "0.00")
        self.assertEqual(stmt["advance_closing_balance"], "2000.00")

        with self.assertRaises(ValueError):
            reverse_supplier_advance(advance, user=self.user)

        reverse_purchase_invoice(invoice, user=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, SupplierAdvance.Status.OPEN)
        self.assertEqual(advance.consumed_amount, Decimal("0"))
        self.assertEqual(self._gl("1190"), Decimal("5000"))
        self.assertEqual(self._gl("2000"), Decimal("0"))

    def test_invoice_larger_than_advance_leaves_payable_remainder(self):
        advance = self._advance("2000")
        invoice = self._post_invoice(100)  # 5,000
        advance.refresh_from_db()
        self.assertEqual(advance.status, SupplierAdvance.Status.CONSUMED)
        self.assertEqual(self._gl("1190"), Decimal("0"))
        self.assertEqual(self._gl("2000"), Decimal("-3000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("3000"))
        status = purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(status["payment_status"], "partial")
        self.assertEqual(status["remaining_amount"], Decimal("3000.00"))

    def test_reverse_advance_restores_cash(self):
        advance = self._advance("4000")
        reverse_supplier_advance(advance, user=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, SupplierAdvance.Status.REVERSED)
        self.assertEqual(self._gl("1190"), Decimal("0"))
        self.assertEqual(self._gl("1000"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("20000"))
        with self.assertRaises(ValueError):
            reverse_supplier_advance(advance, user=self.user)

    def test_api_create_and_reverse(self):
        resp = self.client.post(
            "/api/purchasing/supplier-advances/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "amount": "2500",
                "advance_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["remaining_amount"], "2500.00")
        self.assertEqual(self._gl("1190"), Decimal("2500"))
        resp = self.client.post(f"/api/purchasing/supplier-advances/{resp.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._gl("1190"), Decimal("0"))
