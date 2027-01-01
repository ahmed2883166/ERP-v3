"""تبديل مورّد وخصم المنبع (٣١ ديسمبر).

١) `exchange.difference` كان فرق الإجماليين، والمرتجع يخفّض حساب المورّد
   بصافيه بعد خصم المنبع — فالرقم المحفوظ ما يساويش التغيّر الفعلي في
   الحساب لما يكون في خصم منبع.
٢) فاتورة البديل كانت تبدأ بخصم منبع صفر بينما الأصل خاضع له؛ البديل
   يقوم مقام الأصل بنفس الشروط، فيرث نسبته.
"""

import datetime
from decimal import Decimal

from accounting.services import supplier_control_account
from partners.services import create_supplier_with_opening
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    SupplierExchange,
    SupplierExchangeLine,
)
from purchasing.services import post_purchase_invoice, post_supplier_exchange
from retail.models import Product
from retail.tests import make_company
from django.test import TestCase
from warehouses.models import Warehouse


class SupplierExchangeWhtTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WHTW", name="مخزن", is_default=True
        )
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد خصم", opening_balance=0)
        self.old = Product.objects.create(
            company=self.company,
            name="صنف خصم",
            sku="WHT-A",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.new = Product.objects.create(
            company=self.company,
            name="صنف بديل",
            sku="WHT-B",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=datetime.date.today(),
            payment_method=PurchaseInvoice.PaymentMethod.CREDIT,
            wht_rate=Decimal("3"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.old, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        self.invoice = post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(self.invoice.wht_amount, Decimal("30.00"), "الأصل خاضع لخصم منبع ٣٠")

    def _exchange(self):
        exchange = SupplierExchange.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice,
            exchange_date=datetime.date.today(),
        )
        SupplierExchangeLine.objects.create(
            exchange=exchange,
            side=SupplierExchangeLine.Side.RETURNED,
            product=self.old,
            invoice_line=self.invoice.lines.get(),
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        SupplierExchangeLine.objects.create(
            exchange=exchange,
            side=SupplierExchangeLine.Side.REPLACEMENT,
            product=self.new,
            quantity=Decimal("8"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return exchange

    def test_replacement_invoice_inherits_the_withholding_rate(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)

        replacement = exchange.replacement_invoice
        self.assertEqual(replacement.wht_rate, Decimal("3.00"), "البديل يرث نسبة خصم المنبع")
        self.assertEqual(replacement.wht_amount, Decimal("24.00"), "٨ × ١٠٠ × ٣٪")

    def test_difference_matches_the_actual_supplier_account_change(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)

        control = supplier_control_account(self.company)
        effects = sum(
            (
                line.credit - line.debit
                for line in exchange.replacement_invoice.journal_entry.lines.filter(account=control)
            ),
            Decimal("0"),
        ) + sum(
            (line.credit - line.debit for line in exchange.purchase_return.journal_entry.lines.filter(account=control)),
            Decimal("0"),
        )

        self.assertEqual(exchange.difference, effects.quantize(Decimal("0.01")), "الفرق = التغيّر الفعلي في 2000")
        self.assertEqual(
            exchange.difference,
            Decimal("-194.00"),
            "٧٧٦ (بديل ٨٠٠ − خصم ٢٤) − ٩٧٠ (مرتجع ١٠٠٠ − خصم ٣٠)",
        )
