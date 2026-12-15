"""متبقي فاتورة المورد للتخصيص مع خصم المنبع المرتجع.

قيد المرتجع يخفّض 2000 بصافي المرتجع بعد خصم المنبع، فطرح إجمالي المرتجع
من المتبقي كان يترك فرقًا بقدر خصم المنبع المرتجع: دفعة بقيمة المتبقي
الصحيح تُرفض، أو 10 جنيه تبقى معلّقة على الفاتورة للأبد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, purchase_invoice_remaining_for_allocation
from purchasing.tests import make_company
from retail.models import Product


class AllocationRemainingWithReturnedWhtTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="ALLOC-WHT",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        self.today = datetime.date.today()

    def _invoice(self, qty="10"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
            wht_rate=Decimal("5"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _return(self, invoice, qty):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(qty),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def test_remaining_subtracts_return_net_of_returned_wht(self):
        invoice = self._invoice()  # 1,000 بخصم منبع 50 → مستحق 950
        self.assertEqual(invoice.wht_amount, Decimal("50.00"))
        self._return(invoice, "2")  # مرتجع 200، خصم منبه المرتجع 10
        remaining = purchase_invoice_remaining_for_allocation(self.company, invoice)
        self.assertEqual(remaining, Decimal("760.00"))

    def test_full_return_leaves_nothing(self):
        invoice = self._invoice()
        self._return(invoice, "10")
        self.assertEqual(purchase_invoice_remaining_for_allocation(self.company, invoice), Decimal("0.00"))
