"""مراجعة 14/12 — الدفعة 5: التكلفة الإضافية لا تُحمَّل على بنود الخدمة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import compute_landed_allocations
from procurement.tests import make_company
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from warehouses.models import Warehouse


class LandedCostServiceLineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-S", name="مخزن", is_default=True
        )
        cls.goods = Product.objects.create(
            company=cls.company,
            name="صنف مخزون",
            sku="LC-G",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )
        cls.service = Product.objects.create(
            company=cls.company,
            name="خدمة نقل",
            sku="LC-S",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            is_service=True,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.goods.refresh_from_db()
        self.service.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-LC",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        goods_line = PurchaseOrderLine.objects.create(
            order=order, product=self.goods, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        service_line = PurchaseOrderLine.objects.create(
            order=order, product=self.service, quantity=Decimal("1"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="PI-LC",
            invoice_date=self.today,
        )
        goods_inv = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.goods,
            purchase_order_line=goods_line,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            purchase_order_line=service_line,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, goods_inv

    def test_allocation_skips_service_lines(self):
        invoice, goods_inv = self._invoice()
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number="LC-1",
            document_date=self.today,
            total_amount=Decimal("100"),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal("100"))
        self.assertEqual(invoice.lines.count(), 2)
        rows = compute_landed_allocations(doc)
        self.assertEqual([r["invoice_line"].pk for r in rows], [goods_inv.pk])
        self.assertEqual(rows[0]["allocated_amount"], Decimal("100.00"))
