"""مرتجع بند خدمة وعكس فاتورة شراء مختلطة — بلا مسار مخزون.

الخدمة لا تدخل مخزنًا عند الترحيل، لكن مرتجعها وعكس فاتورتها كانا
يمران على مسار المخزون فيُرفضان بـ«الكمية المتاحة 0» — بلا أي مخرج
تصحيح إلا قيد يدوي. القاعدة: بند الخدمة يتخطى فحوصات وحركات المخزون
تمامًا، ويعكس المصروف (5300) والذمة (2000) فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, Stock, StockMovement


class ServiceLineReturnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        self.supplier.refresh_from_db()

    def _product(self, sku, *, service=False):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=service,
        )

    def _invoice(self, number, rows):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        lines = []
        for product, qty, unit_cost in rows:
            lines.append(
                PurchaseInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal(qty),
                    unit_cost=Decimal(unit_cost),
                    tax_rate=Decimal("0"),
                )
            )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, lines

    def _journal(self, entry):
        rows = {}
        for line in JournalLine.objects.filter(entry=entry).select_related("account"):
            rows[line.account.code] = (line.debit, line.credit)
        return rows

    def test_service_line_partial_return_reverses_expense_only(self):
        service = self._product("SRV-1", service=True)
        invoice, lines = self._invoice("PI-SRV", [(service, "10", "30")])
        movements_before = StockMovement.objects.count()

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-SRV",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=service,
            invoice_line=lines[0],
            quantity=Decimal("3"),
            unit_cost=Decimal("30"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)

        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.POSTED)
        rows = self._journal(pr.journal_entry)
        # 2000 مدين 90 (ذمة المورّد) · 5300 دائن 90 (عكس المصروف)
        self.assertEqual(rows["2000"], (Decimal("90.00"), Decimal("0.00")))
        self.assertEqual(rows["5300"], (Decimal("0.00"), Decimal("90.00")))
        # لا مخزون ولا حركة مخزون لبند خدمة.
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertFalse(Stock.objects.filter(company=self.company, product=service).exists())
        self.assertEqual(pr.lines.get().removed_cost, Decimal("0"))

    def test_mixed_invoice_reversal_passes(self):
        goods = self._product("MIX-GOODS")
        service = self._product("MIX-SRV", service=True)
        invoice, _lines = self._invoice("PI-MIX", [(goods, "5", "50"), (service, "2", "100")])
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=goods).quantity, Decimal("5")
        )

        reverse_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=goods).quantity, Decimal("0")
        )
        # 5300 رجع لصفر مع عكس القيد (مدين 200 · دائن 5300).
        rows = self._journal(invoice.journal_entry)
        self.assertEqual(rows["5300"], (Decimal("200.00"), Decimal("0.00")))

    def test_service_return_cannot_exceed_purchased_quantity(self):
        service = self._product("SRV-CAP", service=True)
        invoice, lines = self._invoice("PI-CAP", [(service, "10", "30")])
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-CAP",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=service,
            invoice_line=lines[0],
            quantity=Decimal("11"),
            unit_cost=Decimal("30"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError) as ctx:
            post_purchase_return(pr, user=self.user)
        self.assertIn("تتجاوز المتبقي القابل للإرجاع", str(ctx.exception))
