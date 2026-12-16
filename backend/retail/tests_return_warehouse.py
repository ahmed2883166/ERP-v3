"""مرتجع بيع بمخزن مختار: الكمية ترجع للمخزن المختار لا مخزن البيع.

بند ٥ (مراجعة أحمد، ١٥/١٢/٢٠٢٦): post_sales_return يحسب
restore_warehouse (المخزن الصريح له الأولوية)، لكن مسار إعادة طبقات
FIFO كان ينادي restore_stock_layers() بلا warehouse، فتعود الكمية
لطبقة ومخزن البيع الأصلي. في شركة بفرع واحد فيه أكثر من مخزن، أرصدة
المخازن لا تطابق المخزن المختار في المرتجع.

المرتجع لنفس مخزن البيع يبقى كما هو: الكمية تُضاف لطبقتها الأصلية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, Stock, StockCostLayer
from retail.services import post_sales_return
from retail.tests import make_company
from warehouses.models import Warehouse


class SalesReturnWarehouseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RWA", name="مخزن البيع", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="RWB", name="مخزن المرتجع")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RW-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
        )
        self.invoice = self._posted_invoice()

    def _posted_invoice(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date(2026, 12, 5)),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def _return(self, quantity="1", warehouse=None):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=datetime.date(2026, 12, 12),
        )
        ret.lines.create(
            product=self.product,
            invoice_line=self.invoice.lines.first(),
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user, warehouse=warehouse)
        return ret

    def test_return_into_another_warehouse_lands_there(self):
        self._return("1", warehouse=self.wh_b)
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, 1)
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, 8)
        # الطبقة عادت في المخزن المختار بتكلفة البيع نفسها.
        b_layers = StockCostLayer.objects.filter(
            branch=self.branch, warehouse=self.wh_b, product=self.product, quantity__gt=0
        )
        self.assertEqual(sum((layer.quantity for layer in b_layers), Decimal("0")), Decimal("1"))
        self.assertEqual(sum((layer.quantity * layer.unit_cost for layer in b_layers), Decimal("0")), Decimal("50.00"))
        a_layers = StockCostLayer.objects.filter(
            branch=self.branch, warehouse=self.wh_a, product=self.product, quantity__gt=0
        )
        self.assertEqual(sum((layer.quantity for layer in a_layers), Decimal("0")), Decimal("8"))

    def test_return_into_the_sale_warehouse_restores_the_original_layer(self):
        before = StockCostLayer.objects.filter(
            branch=self.branch, warehouse=self.wh_a, product=self.product, quantity__gt=0
        ).count()
        self._return("1", warehouse=self.wh_a)
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, 9)
        after = StockCostLayer.objects.filter(
            branch=self.branch, warehouse=self.wh_a, product=self.product, quantity__gt=0
        )
        self.assertEqual(after.count(), before, "المرتجع لنفس المخزن لا يفتح طبقة جديدة")
        self.assertEqual(sum((layer.quantity for layer in after), Decimal("0")), Decimal("9"))

    def test_return_without_explicit_warehouse_returns_to_sale_warehouse(self):
        self._return("1")
        self.assertEqual(Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, 9)
        self.assertFalse(Stock.objects.filter(branch=self.branch, warehouse=self.wh_b, product=self.product).exists())
