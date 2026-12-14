"""مراجعة 14/12 — الدفعة 5: التكلفة الإضافية لا تُحمَّل على بنود الخدمة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import compute_landed_allocations, post_landed_cost
from procurement.tests import make_company
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from warehouses.models import Warehouse


class LandedCostServiceLineTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-S", name="مخزن", is_default=True
        )
        self.goods = Product.objects.create(
            company=self.company,
            name="صنف مخزون",
            sku="LC-G",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة نقل",
            sku="LC-S",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            is_service=True,
        )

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
