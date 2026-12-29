"""بند ١ (متوسط هيكلي) — أمر بيع مؤكد يحجز كميته فلا يُوعد بها عميل آخر.

قبل الإصلاح: تأكيد أمر 40 وحدة لا يغيّر المتاح إطلاقًا، وبيع كل رصيد
المخزن لعميل آخر يُقبل — الأمر المؤكد يبقى بلا بضاعة. الحجز محسوب من
حالة الأوامر (لا حقل جديد)، والفحص عند ترحيل فاتورة البيع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from partners.models import Customer
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    Stock,
    StockCostLayer,
)
from retail.services import convert_order_to_invoice, post_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse


class SalesOrderReservationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف محجوز",
            sku="RSV-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.other = Product.objects.create(
            company=cls.company,
            name="صنف حر",
            sku="RSV-2",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل الحجز")
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH1", name="مخزن رئيسي", is_default=True
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh,
            product=cls.product,
            quantity=Decimal("100"),
        )
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh,
            product=cls.other,
            quantity=Decimal("100"),
        )
        for product in (cls.product, cls.other):
            StockCostLayer.objects.create(
                company=cls.company,
                branch=cls.branch,
                warehouse=cls.wh,
                product=product,
                quantity=Decimal("100"),
                unit_cost=Decimal("10"),
                source_type="test",
                source_id="seed-rsv",
            )

    def _order(self, quantity="40", status=SalesOrder.Status.CONFIRMED):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            order_date=datetime.date.today(),
            status=status,
        )
        SalesOrderLine.objects.create(
            order=order, product=self.product, quantity=Decimal(quantity), unit_price=Decimal("20")
        )
        return order

    def _invoice(self, quantity, product=None):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product or self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def test_confirmed_order_reserves_its_quantity(self):
        self._order("40")

        # 100 في المخزن، 40 محجوزة → 60 متاحة للبيع.
        with self.assertRaisesMessage(ValueError, "محجوزة بأمر بيع مؤكد"):
            self._invoice("70")

    def test_sale_within_the_unreserved_part_is_allowed(self):
        self._order("40")

        invoice = self._invoice("60")

        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_cancelled_order_releases_its_reservation(self):
        order = self._order("40")
        order.status = SalesOrder.Status.CANCELLED
        order.save(update_fields=["status"])

        # بعد الإلغاء كل الـ100 متاحة.
        invoice = self._invoice("100")

        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_draft_order_does_not_reserve(self):
        self._order("40", status=SalesOrder.Status.DRAFT)

        invoice = self._invoice("100")

        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)

    def test_invoicing_the_order_consumes_its_reservation(self):
        order = self._order("40")
        invoice = convert_order_to_invoice(order, created_by=self.user)
        posted = post_sales_invoice(invoice, created_by=self.user)

        self.assertEqual(posted.status, SalesInvoice.Status.POSTED)
        line = order.lines.get()
        self.assertEqual(line.invoiced_quantity, Decimal("40.000"))
        # بعد استهلاك الحجز: 60 متاحة للبيع لعميل آخر، ولا أكثر.
        self.assertEqual(self._invoice("60").status, SalesInvoice.Status.POSTED)

    def test_reservation_is_per_branch(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع آخر", is_main=False)
        other_wh = Warehouse.objects.create(
            company=self.company, branch=other_branch, code="WH2", name="مخزن الفرع الآخر", is_default=True
        )
        Stock.objects.create(
            company=self.company,
            branch=other_branch,
            warehouse=other_wh,
            product=self.product,
            quantity=Decimal("50"),
        )
        StockCostLayer.objects.create(
            company=self.company,
            branch=other_branch,
            warehouse=other_wh,
            product=self.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="seed-rsv-b2",
        )
        self._order("40")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=other_branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("50"),
            unit_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )

        # حجز فرع آخر لا يمنع بيع فرع لا حجز فيه.
        self.assertEqual(post_sales_invoice(invoice, created_by=self.user).status, SalesInvoice.Status.POSTED)
