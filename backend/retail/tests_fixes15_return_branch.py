"""fixes15: فرع مرتجع المبيعات يطابق فرع الفاتورة الأصلية."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockMovement,
)
from retail.serializers import SalesReturnSerializer
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company


class SalesReturnBranchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="منتج",
            sku="BR-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed-br-1",
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-BR",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.invoice = post_sales_invoice(invoice, created_by=self.user)

    def _return(self, number, branch):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            number=number,
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=self.invoice.lines.get(),
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_mismatched_branch_refused_no_movement(self):
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("8"))
        movements_before = StockMovement.objects.count()
        ret = self._return("SR-BR-X", self.other_branch)
        with self.assertRaisesMessage(ValueError, "لا يطابق فرع الفاتورة الأصلية"):
            post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)
        self.assertIsNone(ret.journal_entry_id)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("8"))
        self.assertFalse(Stock.objects.filter(branch=self.other_branch, product=self.product).exists())

    def test_serializer_refuses_mismatched_branch(self):
        serializer = SalesReturnSerializer(
            data={
                "branch": self.other_branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": self.invoice.pk,
                "return_date": datetime.date.today().isoformat(),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": self.invoice.lines.get().pk,
                        "quantity": "1",
                        "unit_price": "100",
                    }
                ],
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("branch", serializer.errors)

    def test_matching_branch_accepted(self):
        ret = self._return("SR-BR-OK", self.branch)
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("9"))
