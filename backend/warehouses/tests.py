"""اختبارات المخازن ومواقع التخزين — حزمة النواقص العشرة (البند 4).

تغطي: المخزن الافتراضي والرجوع إليه، الاستلام/الصرف حسب المخزن
(FIFO/AVG)، التحويل بين مخزنين في نفس الفرع وبين فرعين، استلام
بلا مخزن بعد إنشاء افتراضي، عكس/مرتجع يعود لنفس المخزن، التسوية
والجرد حسب المخزن، رصيد الموقع، وواجهة API للمخازن والتحويلات.
"""

import datetime
import itertools
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product, Stock, StockCostLayer, StockMovement
from retail.services import (
    post_sales_invoice,
    post_sales_return,
    post_stock_adjustment,
    post_stock_transfer,
    reverse_sales_invoice,
)
from retail.tests import make_company
from warehouses.models import StorageLocation, Warehouse, WarehouseTransfer
from warehouses.services import (
    ensure_default_warehouse,
    get_default_warehouse,
    location_balance,
    post_warehouse_transfer,
    resolve_warehouse,
)


def _product(company, sku, method="FIFO"):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method=method,
    )


_RECEIVE_SEQ = itertools.count(1)


def _receive(company, branch, product, qty, cost, warehouse=None, **kw):
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        source_type="test",
        source_id=f"{product.sku}-{qty}-{cost}-{next(_RECEIVE_SEQ)}",
        warehouse=warehouse,
        **kw,
    )


class WarehouseDefaultTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = _product(self.company, "W-DEF")

    def test_no_default_warehouse_initially(self):
        self.assertIsNone(get_default_warehouse(self.company, self.branch))

    def test_ensure_default_creates_main_warehouse(self):
        wh = ensure_default_warehouse(self.company, self.branch)
        self.assertEqual(wh.code, "MAIN")
        self.assertTrue(wh.is_default)
        self.assertEqual(get_default_warehouse(self.company, self.branch).pk, wh.pk)

    def test_receive_without_warehouse_uses_legacy_null_row(self):
        # بلا مخزن افتراضي: الاستلام يذهب للصف القديم بلا مخزن.
        _receive(self.company, self.branch, self.product, 10, 50)
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertIsNone(stock.warehouse)
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_receive_without_warehouse_after_default_uses_default(self):
        wh = ensure_default_warehouse(self.company, self.branch)
        _receive(self.company, self.branch, self.product, 10, 50)
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.warehouse_id, wh.pk)
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_legacy_rows_adopted_when_default_created(self):
        _receive(self.company, self.branch, self.product, 10, 50)
        wh = ensure_default_warehouse(self.company, self.branch)
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.warehouse_id, wh.pk)
        self.assertEqual(stock.quantity, Decimal("10"))
        self.assertEqual(StockMovement.objects.filter(product=self.product, warehouse__isnull=True).count(), 0)

    def test_resolve_rejects_warehouse_of_other_branch(self):
        other = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        wh = Warehouse.objects.create(company=self.company, branch=other, code="WH2", name="مخزن 2")
        with self.assertRaises(ValueError):
            resolve_warehouse(self.company, self.branch, wh)


class WarehouseScopedCostingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.product = _product(self.company, "W-FIFO")
        self.avg_product = _product(self.company, "W-AVG", method="AVG")

    def test_receipts_isolated_per_warehouse(self):
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 5, 70, warehouse=self.wh_b)
        a = Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product)
        b = Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product)
        self.assertEqual(a.quantity, Decimal("10"))
        self.assertEqual(b.quantity, Decimal("5"))
        # طبقات FIFO منفصلة لكل مخزن.
        self.assertEqual(StockCostLayer.objects.filter(warehouse=self.wh_a).count(), 1)
        self.assertEqual(StockCostLayer.objects.filter(warehouse=self.wh_b).count(), 1)

    def test_consume_uses_only_own_warehouse_layers_fifo(self):
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 10, 70, warehouse=self.wh_b)
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            source_type="test",
            source_id="sell-b",
            warehouse=self.wh_b,
        )
        self.assertEqual(cogs, Decimal("280.00"))  # 4 × 70 من مخزن ب فقط
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("10")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("6")
        )

    def test_consume_more_than_warehouse_stock_fails(self):
        _receive(self.company, self.branch, self.product, 3, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_b)
        with self.assertRaises(ValueError):
            consume_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("4"),
                source_type="test",
                source_id="over-a",
                warehouse=self.wh_a,
            )

    def test_avg_average_is_per_warehouse(self):
        _receive(self.company, self.branch, self.avg_product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.avg_product, 10, 100, warehouse=self.wh_b)
        a = Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.avg_product)
        b = Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.avg_product)
        self.assertEqual(a.average_cost, Decimal("50.0000"))
        self.assertEqual(b.average_cost, Decimal("100.0000"))
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.avg_product,
            quantity=Decimal("2"),
            source_type="test",
            source_id="avg-b",
            warehouse=self.wh_b,
        )
        self.assertEqual(cogs, Decimal("200.00"))

    def test_stock_value_per_warehouse_and_branch_total(self):
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 10, 70, warehouse=self.wh_b)
        self.assertEqual(stock_value(self.company, self.branch, self.product, warehouse=self.wh_a), Decimal("500.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product, warehouse=self.wh_b), Decimal("700.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1200.00"))


class WarehouseTransferTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.wh_c = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="C", name="مخزن ج", is_default=True
        )
        self.product = _product(self.company, "W-TRF")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch, self.product, 10, 70, warehouse=self.wh_a)

    def _make_transfer(self, from_wh, to_wh, qty, branch=None):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=branch or self.branch,
            from_warehouse=from_wh,
            to_warehouse=to_wh,
            number="",
            transfer_date=datetime.date.today(),
        )
        transfer.number = f"WT-{transfer.pk:05d}"
        transfer.save(update_fields=["number"])
        transfer.lines.create(product=self.product, quantity=Decimal(str(qty)))
        return transfer

    def test_same_branch_transfer_moves_layers_branch_total_unchanged(self):
        transfer = self._make_transfer(self.wh_a, self.wh_b, 12)
        post_warehouse_transfer(transfer, created_by=self.user)
        self.assertEqual(transfer.status, "POSTED")
        a = Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product)
        b = Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product)
        self.assertEqual(a.quantity, Decimal("8"))
        self.assertEqual(b.quantity, Decimal("12"))
        # FIFO: المنقول 10×50 + 2×70 = 640
        self.assertEqual(stock_value(self.company, self.branch, self.product, warehouse=self.wh_b), Decimal("640.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1200.00"))  # إجمالي الفرع ثابت
        self.assertEqual(
            StockMovement.objects.filter(source_type="warehouse_transfer", source_id=transfer.number).count(), 2
        )  # خروج + دخول

    def test_same_branch_transfer_insufficient_fails(self):
        transfer = self._make_transfer(self.wh_a, self.wh_b, 25)
        with self.assertRaises(ValueError):
            post_warehouse_transfer(transfer, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("20")
        )

    def test_cross_branch_transfer_moves_stock(self):
        transfer = self._make_transfer(self.wh_a, self.wh_c, 5)
        post_warehouse_transfer(transfer, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("15")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch2, warehouse=self.wh_c, product=self.product).quantity, Decimal("5")
        )
        self.assertEqual(stock_value(self.company, self.branch2, self.product, warehouse=self.wh_c), Decimal("250.00"))

    def test_posted_transfer_cannot_be_cancelled(self):
        from warehouses.services import cancel_warehouse_transfer

        transfer = self._make_transfer(self.wh_a, self.wh_b, 2)
        post_warehouse_transfer(transfer, created_by=self.user)
        with self.assertRaises(ValueError):
            cancel_warehouse_transfer(transfer)


class WarehouseSaleReturnTests(TestCase):
    """بيع/مرتجع/تسوية عبر المخزن الافتراضي — العكس يعود لنفس المخزن."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        from retail.tests import make_approver
        from partners.services import create_customer_with_opening

        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.product = _product(self.company, "W-SALE")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_b)
        self.today = datetime.date.today()

    def _posted_invoice(self, qty):
        from retail.models import SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{qty}-test",
            invoice_date=self.today,
            payment_method="CREDIT",
            status="APPROVED",
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user, warehouse=self.wh_b)

    def test_sale_consumes_named_warehouse_and_reverse_restores_it(self):
        invoice = self._posted_invoice(3)
        self.assertEqual(invoice.status, "POSTED")
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("7")
        )
        reverse_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("10")
        )

    def test_sale_from_empty_warehouse_fails_despite_other_stock(self):
        # مخزن أ فيه 5 فقط — بيع 6 منه مرفوض رغم أن مخزن ب فيه 10.
        _receive(self.company, self.branch, self.product, 5, 50, warehouse=self.wh_a)
        from retail.models import SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FAIL",
            invoice_date=self.today,
            payment_method="CREDIT",
            status="APPROVED",
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("6"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            post_sales_invoice(invoice, created_by=self.user, warehouse=self.wh_a)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("5")
        )

    def test_sales_return_goes_back_to_sale_warehouse(self):
        from retail.models import SalesReturn, SalesReturnLine

        invoice = self._posted_invoice(4)
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="RET-1",
            return_date=self.today,
        )
        line = invoice.lines.first()
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("8")
        )

    def test_adjustment_in_named_warehouse(self):
        from retail.models import StockAdjustment, StockAdjustmentLine

        adj = StockAdjustment.objects.create(
            company=self.company, branch=self.branch, number="ADJ-W1", adjustment_date=self.today
        )
        StockAdjustmentLine.objects.create(
            adjustment=adj, product=self.product, system_quantity=Decimal("10"), counted_quantity=Decimal("12")
        )
        post_stock_adjustment(adj, created_by=self.user, warehouse=self.wh_b)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("12")
        )

    def test_branch_transfer_between_warehouses_via_service(self):
        from retail.models import StockTransfer

        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            number="TRF-W1",
            transfer_date=self.today,
        )
        transfer.lines.create(product=self.product, quantity=Decimal("4"))
        post_stock_transfer(transfer, created_by=self.user, from_warehouse=self.wh_b, to_warehouse=self.wh_a)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_b, product=self.product).quantity, Decimal("6")
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity, Decimal("4")
        )


class StorageLocationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.zone = StorageLocation.objects.create(
            company=self.company, warehouse=self.wh, code="Z1", name="منطقة 1", kind="ZONE"
        )
        self.shelf = StorageLocation.objects.create(
            company=self.company, warehouse=self.wh, parent=self.zone, code="S1", name="رف 1", kind="SHELF"
        )
        self.product = _product(self.company, "W-LOC")

    def test_full_path(self):
        self.assertEqual(self.shelf.full_path, "A / Z1 / S1")

    def test_location_balance_from_movements(self):
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh, location=self.shelf)
        _receive(self.company, self.branch, self.product, 4, 50, warehouse=self.wh)
        self.assertEqual(
            location_balance(company=self.company, warehouse=self.wh, location=self.shelf, product=self.product),
            Decimal("10"),
        )
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            source_type="test",
            source_id="loc-sell",
            warehouse=self.wh,
            location=self.shelf,
        )
        self.assertEqual(
            location_balance(company=self.company, warehouse=self.wh, location=self.shelf, product=self.product),
            Decimal("7"),
        )

    def test_location_parent_must_share_warehouse(self):
        from warehouses.services import create_location

        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        with self.assertRaises(ValueError):
            create_location(company=self.company, warehouse=other, code="X1", name="موقع", parent=self.zone)


class WarehouseApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product = _product(self.company, "W-API")
        self.today = str(datetime.date.today())

    def test_create_warehouse_and_set_default_via_api(self):
        resp = self.client.post(
            "/api/warehouses/warehouses/",
            {
                "branch": self.branch.pk,
                "code": "A",
                "name": "مخزن أ",
                "is_default": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wh_id = resp.data["id"]
        resp = self.client.post(f"/api/warehouses/warehouses/{wh_id}/set-default/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["is_default"])
        resp = self.client.get(f"/api/warehouses/warehouses/?company={self.company.pk}&branch={self.branch.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)

    def test_stock_endpoint_filters_by_warehouse(self):
        wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=wh_a)
        _receive(self.company, self.branch, self.product, 3, 50, warehouse=wh_b)
        resp = self.client.get(f"/api/retail/stock/?company={self.company.pk}&warehouse={wh_b.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["quantity"], "3.000")
        self.assertEqual(resp.data["results"][0]["warehouse"], wh_b.pk)

    def test_create_and_post_warehouse_transfer_via_api(self):
        wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=wh_a)
        resp = self.client.post(
            "/api/warehouses/transfers/",
            {
                "branch": self.branch.pk,
                "from_warehouse": wh_a.pk,
                "to_warehouse": wh_b.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "4"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        transfer_id = resp.data["id"]
        self.assertTrue(resp.data["number"].startswith("WT-"))
        resp = self.client.post(f"/api/warehouses/transfers/{transfer_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=wh_b, product=self.product).quantity, Decimal("4")
        )

    def test_location_crud_and_hierarchy_via_api(self):
        wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        resp = self.client.post(
            "/api/warehouses/locations/",
            {
                "warehouse": wh.pk,
                "code": "Z1",
                "name": "منطقة 1",
                "kind": "ZONE",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        zone_id = resp.data["id"]
        resp = self.client.post(
            "/api/warehouses/locations/",
            {
                "warehouse": wh.pk,
                "parent": zone_id,
                "code": "S1",
                "name": "رف 1",
                "kind": "SHELF",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["full_path"], "A / Z1 / S1")
        resp = self.client.get(f"/api/warehouses/locations/?company={self.company.pk}&warehouse={wh.pk}&parent=null")
        self.assertEqual(len(resp.data["results"]), 1)


class WarehouseTransferTrackingScenarioTests(TestCase):
    """تحويل بين فرعين بتشغيلات وسيريالات — لا تحويل عادي فقط."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="B", name="ب", is_default=True
        )

    def _transfer(self, product, qty, number, **line_kw):
        from warehouses.models import WarehouseTransferLine

        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date.today(),
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(str(qty)), **line_kw)
        return post_warehouse_transfer(transfer, created_by=self.user)

    def test_cross_branch_batch_transfer_preserves_batch_and_expiry(self):
        from retail.models import ProductBatch

        product = _product(self.company, "W-BATCH")
        product.tracking_mode = Product.TrackingMode.BATCH
        product.save(update_fields=["tracking_mode"])
        _receive(self.company, self.branch, product, 10, 50, warehouse=self.wh_a)
        expiry = datetime.date.today() + datetime.timedelta(days=90)
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="LOT-1",
            expiry_date=expiry,
            quantity=Decimal("10"),
        )
        self._transfer(product, 4, "WT-B1", batch=batch)
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("6"))
        dest = ProductBatch.objects.get(branch=self.branch2, product=product, batch_number="LOT-1")
        self.assertEqual(dest.quantity, Decimal("4"))
        self.assertEqual(dest.expiry_date, expiry)
        self.assertEqual(Stock.objects.get(branch=self.branch2, product=product).quantity, Decimal("4"))

    def test_cross_branch_serial_transfer_moves_serials(self):
        from retail.models import ProductSerial

        product = _product(self.company, "W-SER")
        product.tracking_mode = Product.TrackingMode.SERIAL
        product.save(update_fields=["tracking_mode"])
        _receive(self.company, self.branch, product, 3, 50, warehouse=self.wh_a)
        for sn in ("SN-1", "SN-2", "SN-3"):
            ProductSerial.objects.create(company=self.company, branch=self.branch, product=product, serial_number=sn)
        self._transfer(product, 2, "WT-S1", serial_numbers=["SN-1", "SN-2"])
        moved = ProductSerial.objects.filter(serial_number__in=["SN-1", "SN-2"])
        self.assertTrue(all(s.branch_id == self.branch2.pk for s in moved))
        self.assertEqual(ProductSerial.objects.get(serial_number="SN-3").branch_id, self.branch.pk)
        self.assertEqual(Stock.objects.get(branch=self.branch2, product=product).quantity, Decimal("2"))
