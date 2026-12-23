"""بند ٣ (جرد ٢٣ ديسمبر) — خصم المورّد كحقل مستقل على فاتورة الشراء.

المرحلة الأولى (قرار ١٨/١٢): خصم تجاري يخفّض قيمة البضاعة وأساس
الضريبة معًا، ويُنزل قيمة طبقة التكلفة بنصيبه — بلا أي مسار شراء نقدي.
قبل الإصلاح كان الخصم مدفونًا في تكلفة البند: لا حقل، ولا أساس ضريبة
صحيح، ولا أثر تدقيقي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from currency.tests import make_company
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product, StockCostLayer


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class PurchaseDiscountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            sku="D23-DISC-1",
            name="صنف خصم",
            cost_method="FIFO",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )

    def _invoice(self, discount=None):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-D23-DISC",
            invoice_date=self.today,
            **({"discount_amount": discount} if discount is not None else {}),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        from purchasing.services import apply_invoice_currency_totals

        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_discount_reduces_the_tax_basis_and_the_stock_layer(self):
        invoice = self._invoice(Decimal("200"))

        # ١٠×١٠٠ = ١٠٠٠، خصم ٢٠٠ ⇒ أساس الضريبة ٨٠٠ ⇒ ضريبة ١٤٪ = ١١٢.
        self.assertEqual(invoice.subtotal, Decimal("1000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("200.00"))
        self.assertEqual(invoice.tax_total, Decimal("112.00"))
        self.assertEqual(invoice.total, Decimal("912.00"))

        # المخزون بقيمة البضاعة بعد الخصم، والذمة بإجمالي الفاتورة.
        self.assertEqual(gl(self.company, "1200"), Decimal("800.00"))
        self.assertEqual(gl(self.company, "2100"), Decimal("112.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-912.00"))
        layer = StockCostLayer.objects.get(company=self.company, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("80.0000"))
        self.assertEqual(layer.quantity * layer.unit_cost, Decimal("800.00"))

    def test_invoice_without_discount_is_unchanged(self):
        invoice = self._invoice()
        self.assertEqual(invoice.discount_amount, Decimal("0.00"))
        self.assertEqual(invoice.tax_total, Decimal("140.00"))
        self.assertEqual(invoice.total, Decimal("1140.00"))
        self.assertEqual(gl(self.company, "1200"), Decimal("1000.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-1140.00"))

    def test_discount_above_the_goods_value_is_refused(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-D23-DISC-BIG",
            invoice_date=self.today,
            discount_amount=Decimal("5000"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        from purchasing.services import apply_invoice_currency_totals

        with self.assertRaisesMessage(ValueError, "أكبر من إجمالي البنود"):
            apply_invoice_currency_totals(invoice)

    def test_returning_part_of_a_discounted_invoice_uses_the_discounted_cost(self):
        """مرتجع نصف الكمية يخرج بتكلفة الطبقة بعد الخصم، لا بسعر البند."""
        from purchasing.models import PurchaseReturn, PurchaseReturnLine
        from purchasing.services import post_purchase_return

        invoice = self._invoice(Decimal("200"))
        invoice_line = invoice.lines.get()
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-D23-DISC",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pr, user=self.user)

        # ٥ وحدات من ١٠: المخزون ينقص ٤٠٠ (٥×٨٠)، والذمة تنقص بنصيبها.
        self.assertEqual(gl(self.company, "1200"), Decimal("400.00"))
        self.assertEqual(gl(self.company, "5100"), Decimal("0.00"))
