"""مرتجع الخدمة لا يرجّع مخزونًا + عكس فاتورة مختلطة (بند ٥).

الخدمة (`Product.is_service=True`) ليست بضاعة: مرتجع بيعها أو شرائها لا
يُنشئ حركة مخزون ولا تكلفة بضاعة مباعة، وعكس فاتورة فيها سلعة وخدمة
يعيد مخزون السلعة فقط ويكمل بلا خطأ.

التستات تُثبت السلوك الصحيح على الكود الحالي (لو رجع العيب تفشل).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn
from purchasing.services import post_purchase_invoice, post_purchase_return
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
from retail.services import post_sales_invoice, post_sales_return, reverse_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse


class ServiceReturnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="SRV", name="مخزن الخدمة", is_default=True
        )
        cls.goods = Product.objects.create(
            company=cls.company,
            name="سلعة",
            sku="GOODS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.service = Product.objects.create(
            company=cls.company,
            name="خدمة تركيب",
            sku="SVC-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("300"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            is_service=True,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.goods,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=cls.warehouse,
            movement_date=cls.today,
        )

    def _stock_quantity(self, product):
        return sum(
            (row.quantity for row in Stock.objects.filter(company=self.company, branch=self.branch, product=product)),
            Decimal("0"),
        )

    def _movements(self, product):
        return StockMovement.objects.filter(company=self.company, product=product)

    def _mixed_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        goods_line = SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.goods, quantity=Decimal("2"), unit_price=Decimal("90"), tax_rate=Decimal("0")
        )
        service_line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("300"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice, goods_line, service_line

    def test_service_sales_return_does_not_move_stock(self):
        invoice, _goods_line, service_line = self._mixed_invoice()
        before = self._stock_quantity(self.goods)

        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
            status=SalesReturn.Status.DRAFT,
        )
        return_line = SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.service,
            invoice_line=service_line,
            quantity=Decimal("1"),
            unit_price=Decimal("300"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)

        return_line.refresh_from_db()
        self.assertEqual(self._movements(self.service).count(), 0, "مرتجع الخدمة ما يعملش حركة مخزون")
        self.assertEqual(self._stock_quantity(self.goods), before, "رصيد السلعة ما يتغيّرش بمرتجع خدمة")
        self.assertEqual(return_line.cogs_amount, Decimal("0"))

    def test_reversing_mixed_invoice_restores_goods_only(self):
        invoice, _goods_line, _service_line = self._mixed_invoice()
        self.assertEqual(self._stock_quantity(self.goods), Decimal("8"))

        reverse_sales_invoice(invoice, created_by=self.user, reason="عكس فاتورة مختلطة")

        self.assertEqual(self._stock_quantity(self.goods), Decimal("10"), "السلعة ترجع للمخزون")
        self.assertEqual(self._movements(self.service).count(), 0, "الخدمة ما تعملش حركة مخزون في العكس")

    def test_service_purchase_return_does_not_move_stock(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, invoice_date=self.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.goods,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        service_line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, self.user)
        before = self._stock_quantity(self.goods)

        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-SVC-1",
            return_date=self.today,
        )
        purchase_return.lines.create(
            product=self.service,
            invoice_line=service_line,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(purchase_return, self.user)

        self.assertEqual(self._movements(self.service).count(), 0, "مرتجع شراء الخدمة ما يعملش حركة مخزون")
        self.assertEqual(self._stock_quantity(self.goods), before)
