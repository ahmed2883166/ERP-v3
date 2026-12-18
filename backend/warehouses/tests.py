"""اختبارات المخازن ومواقع التخزين — حزمة النواقص العشرة (البند 4).

تغطي: المخزن الافتراضي والرجوع إليه، الاستلام/الصرف حسب المخزن
(FIFO/AVG)، التحويل بين مخزنين في نفس الفرع وبين فرعين، استلام
بلا مخزن بعد إنشاء افتراضي، عكس/مرتجع يعود لنفس المخزن، التسوية
والجرد حسب المخزن، رصيد الموقع، وواجهة API للمخازن والتحويلات.
"""

import datetime
import itertools
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from permissions.services import assign_role, seed_default_roles
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product, ProductBatch, Stock, StockCostLayer, StockMovement
from retail.services import (
    post_sales_invoice,
    post_sales_return,
    post_stock_adjustment,
    post_stock_transfer,
    reverse_sales_invoice,
)
from retail.tests import make_company
from warehouses.models import StorageLocation, Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import (
    cancel_warehouse_transfer,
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
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            number="ADJ-W1",
            adjustment_date=self.today,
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
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # أول مخزن نشط في الفرع يصبح افتراضيه تلقائيًا؛ is_default للقراءة فقط.
        self.assertTrue(resp.data["is_default"])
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
        # المسودة بلا رقم — الرقم يُمنح لحظة الترحيل.
        self.assertEqual(resp.data["number"], "")
        resp = self.client.post(f"/api/warehouses/transfers/{transfer_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertTrue(resp.data["number"].startswith("WT-"))
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=wh_b, product=self.product).quantity, Decimal("4")
        )

    def test_post_transfer_insufficient_stock_refused_via_api(self):
        """S3-03: كمية أكبر من المتاح في مخزن المصدر يرفضها الخادم (400)،
        ويبقى التحويل مسودة بلا أي حركة مخزون — فلا يمر نصف التحويل."""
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
                "lines": [{"product": self.product.pk, "quantity": "25"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        transfer_id = resp.data["id"]
        resp = self.client.post(f"/api/warehouses/transfers/{transfer_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المتاح", str(resp.data["detail"]))
        transfer = WarehouseTransfer.objects.get(pk=transfer_id)
        self.assertEqual(transfer.status, "DRAFT")
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=wh_a, product=self.product).quantity,
            Decimal("10"),
        )
        self.assertFalse(Stock.objects.filter(branch=self.branch, warehouse=wh_b, product=self.product).exists())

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
        """تحويل تشغيلة: التكلفة المنقولة تكلفة التشغيلة لا أقدم طبقة.

        المخزن فيه رصيد قديم بتكلفة 50 وتشغيلة LOT-1 بتكلفة 100؛
        تحويل 4 من التشغيلة يُكلَّف 400 (لا 200)، وطبقات الوجهة
        موسومة بتشغيلة الوجهة نفسها.
        """
        from retail.models import ProductBatch, StockCostLayer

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
        _receive(self.company, self.branch, product, 10, 100, warehouse=self.wh_a, batch=batch)
        transfer = self._transfer(product, 4, "WT-B1", batch=batch)
        line = transfer.lines.get()
        self.assertEqual(line.unit_cost, Decimal("100.0000"))
        self.assertEqual(line.unit_cost * line.quantity, Decimal("400"))
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("6"))
        dest = ProductBatch.objects.get(branch=self.branch2, product=product, batch_number="LOT-1")
        self.assertEqual(dest.quantity, Decimal("4"))
        self.assertEqual(dest.expiry_date, expiry)
        self.assertEqual(Stock.objects.get(branch=self.branch2, product=product).quantity, Decimal("4"))
        # طبقات الوجهة موسومة بتشغيلة الوجهة وبتكلفة التشغيلة (100).
        dest_layers = StockCostLayer.objects.filter(branch=self.branch2, product=product)
        self.assertEqual(sum((layer.quantity for layer in dest_layers), Decimal("0")), Decimal("4"))
        self.assertTrue(all(layer.batch_id == dest.pk for layer in dest_layers))
        self.assertEqual(sum((layer.quantity * layer.unit_cost for layer in dest_layers), Decimal("0")), Decimal("400"))
        # طبقات المصدر: تشغيلة LOT-1 نقصت 4 وطبقات الـ50 لم تُمس.
        source_batch_layers = StockCostLayer.objects.filter(branch=self.branch, product=product, batch=batch)
        self.assertEqual(sum((layer.quantity for layer in source_batch_layers), Decimal("0")), Decimal("6"))
        untagged = StockCostLayer.objects.filter(branch=self.branch, product=product, batch__isnull=True)
        self.assertEqual(sum((layer.quantity for layer in untagged), Decimal("0")), Decimal("10"))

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


class WarehouseBranchIsolationTests(TestCase):
    """عزل الفروع في المخازن ومواقع التخزين (ملاحظة 7).

    مستخدم محدود بفرع لا يرى ولا يكتب مخازن أو مواقع تخزين فرع آخر في
    الشركة نفسها، ومدير الشركة (branch:all) يبقى يرى كل الفروع ويعمل فيها.
    """

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_own = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="OWN", name="مخزن الفرع الأول", is_default=True
        )
        self.wh_other = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="OTH", name="مخزن الفرع الثاني", is_default=True
        )
        self.loc_own = StorageLocation.objects.create(
            company=self.company,
            warehouse=self.wh_own,
            code="Z1",
            name="منطقة الفرع الأول",
            kind=StorageLocation.Kind.ZONE,
        )
        self.loc_other = StorageLocation.objects.create(
            company=self.company,
            warehouse=self.wh_other,
            code="Z2",
            name="منطقة الفرع الثاني",
            kind=StorageLocation.Kind.ZONE,
        )
        self.product = _product(self.company, "W-SCOPE")
        _receive(self.company, self.branch2, self.product, 7, 50, warehouse=self.wh_other)
        roles = seed_default_roles(self.company)
        self.limited = User.objects.create_user(
            username="branch_wh7",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def _list_ids(self, path):
        resp = self.client.get(path, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return {row["id"] for row in resp.data["results"]}

    # --- القراءة: فرع آخر غير مرئي ---

    def test_warehouse_list_shows_own_branch_only(self):
        self.assertEqual(self._list_ids("/api/warehouses/warehouses/"), {self.wh_own.pk})

    def test_other_branch_warehouse_detail_is_404(self):
        resp = self.client.get(f"/api/warehouses/warehouses/{self.wh_other.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_other_branch_warehouse_stock_is_404(self):
        resp = self.client.get(f"/api/warehouses/warehouses/{self.wh_other.pk}/stock/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_location_list_shows_own_branch_only(self):
        self.assertEqual(self._list_ids("/api/warehouses/locations/"), {self.loc_own.pk})

    def test_other_branch_location_detail_and_balances_are_404(self):
        for suffix in ("", "balances/"):
            resp = self.client.get(f"/api/warehouses/locations/{self.loc_other.pk}/{suffix}", format="json")
            self.assertEqual(resp.status_code, 404, (suffix, resp.content))

    def test_branch_header_for_other_branch_is_refused(self):
        resp = self.client.get("/api/warehouses/warehouses/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    # --- الكتابة: لا إنشاء ولا نقل إلى فرع آخر ---

    def test_create_warehouse_in_other_branch_refused(self):
        resp = self.client.post(
            "/api/warehouses/warehouses/",
            {"branch": self.branch2.pk, "code": "NEW", "name": "مخزن جديد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(Warehouse.objects.filter(company=self.company, code="NEW").exists())

    def test_create_warehouse_without_branch_defaults_to_own_branch(self):
        resp = self.client.post("/api/warehouses/warehouses/", {"code": "NEW", "name": "مخزن جديد"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_update_cannot_move_warehouse_to_other_branch(self):
        resp = self.client.patch(
            f"/api/warehouses/warehouses/{self.wh_own.pk}/", {"branch": self.branch2.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.wh_own.refresh_from_db()
        self.assertEqual(self.wh_own.branch_id, self.branch.pk)

    def test_create_location_in_other_branch_warehouse_refused(self):
        resp = self.client.post(
            "/api/warehouses/locations/",
            {"warehouse": self.wh_other.pk, "code": "Z9", "name": "منطقة ٩", "kind": "ZONE"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(StorageLocation.objects.filter(company=self.company, code="Z9").exists())

    def test_update_location_to_other_branch_warehouse_refused(self):
        resp = self.client.patch(
            f"/api/warehouses/locations/{self.loc_own.pk}/", {"warehouse": self.wh_other.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.loc_own.refresh_from_db()
        self.assertEqual(self.loc_own.warehouse_id, self.wh_own.pk)

    def test_create_location_in_own_warehouse_still_works(self):
        resp = self.client.post(
            "/api/warehouses/locations/",
            {"warehouse": self.wh_own.pk, "code": "Z3", "name": "منطقة ٣", "kind": "ZONE"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    # --- مدير الشركة (branch:all): كل الفروع كما هي ---

    def test_company_level_user_sees_every_branch_with_all_scope(self):
        self.client.force_authenticate(user=self.admin)
        # بلا اختيار صريح النطاق فرع المستخدم نفسه (سلوك النظام كله) —
        # و«كل الفروع» بطلب صريح (X-Branch: all).
        resp = self.client.get("/api/warehouses/warehouses/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in resp.data["results"]}, {self.wh_own.pk, self.wh_other.pk})
        resp = self.client.get(f"/api/warehouses/warehouses/{self.wh_other.pk}/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(
            f"/api/warehouses/warehouses/{self.wh_other.pk}/stock/", HTTP_X_BRANCH="all", format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["quantity"] for row in resp.data], ["7.000"])
        resp = self.client.get("/api/warehouses/locations/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in resp.data["results"]}, {self.loc_own.pk, self.loc_other.pk})

    def test_company_level_user_can_create_and_move_across_branches(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/warehouses/warehouses/",
            {"branch": self.branch2.pk, "code": "NEW2", "name": "مخزن ثانٍ جديد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        new_id = resp.data["id"]
        self.assertEqual(resp.data["branch"], self.branch2.pk)
        resp = self.client.post(
            "/api/warehouses/locations/",
            {"warehouse": new_id, "code": "Z5", "name": "منطقة ٥", "kind": "ZONE"},
            HTTP_X_BRANCH=str(self.branch2.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.patch(
            f"/api/warehouses/warehouses/{new_id}/",
            {"branch": self.branch.pk},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    # --- قراءة خفيفة لاختيار وجهة تحويل بين فرعين ---

    def test_lookup_lists_every_branch_with_light_fields(self):
        resp = self.client.get("/api/warehouses/warehouses/lookup/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["id"]: row for row in resp.data}
        self.assertEqual(set(rows), {self.wh_own.pk, self.wh_other.pk})
        for row in rows.values():
            self.assertEqual(set(row), {"id", "code", "name", "branch", "branch_name"})
        self.assertEqual(rows[self.wh_other.pk]["branch"], self.branch2.pk)
        self.assertEqual(rows[self.wh_other.pk]["branch_name"], self.branch2.name)

    # --- تحويل بين فرعين: الوجهة في فرع آخر مشروعة، والمصدر في فرع آخر ممنوع ---

    def _transfer_body(self, from_wh, to_wh, **extra):
        return {
            "from_warehouse": from_wh.pk,
            "to_warehouse": to_wh.pk,
            "transfer_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": "1"}],
            **extra,
        }

    def test_transfer_to_other_branch_from_own_warehouse_allowed(self):
        resp = self.client.post(
            "/api/warehouses/transfers/",
            self._transfer_body(self.wh_own, self.wh_other),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_transfer_from_other_branch_warehouse_refused(self):
        resp = self.client.post(
            "/api/warehouses/transfers/",
            self._transfer_body(self.wh_other, self.wh_own),
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(WarehouseTransfer.objects.filter(company=self.company).exists())

    def test_transfer_recorded_on_other_branch_refused(self):
        resp = self.client.post(
            "/api/warehouses/transfers/",
            self._transfer_body(self.wh_own, self.wh_other, branch=self.branch2.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_company_level_user_can_transfer_between_branches(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/warehouses/transfers/",
            self._transfer_body(self.wh_other, self.wh_own),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch2.pk)

    # --- كمية الصنف في مخازن الفروع الأخرى: كمية فقط بلا أي رقم مالي ---

    def _availability(self, product):
        resp = self.client.get(f"/api/warehouses/warehouses/availability/?product={product.pk}", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return {row["warehouse_id"]: row for row in resp.data}

    def test_availability_shows_other_branch_quantity_without_money(self):
        rows = self._availability(self.product)
        self.assertEqual(set(rows), {self.wh_own.pk, self.wh_other.pk})
        other = rows[self.wh_other.pk]
        self.assertEqual(other["quantity"], "7.000")
        self.assertEqual(other["branch"], self.branch2.pk)
        self.assertEqual(other["branch_name"], self.branch2.name)
        self.assertEqual(rows[self.wh_own.pk]["quantity"], "0")
        for row in rows.values():
            self.assertEqual(
                set(row),
                {"warehouse_id", "warehouse_code", "warehouse_name", "branch", "branch_name", "quantity"},
            )
            # لا تكلفة ولا قيمة ولا أي رقم مالي في الرد.
            for key in row:
                for banned in ("cost", "value", "price", "amount"):
                    self.assertNotIn(banned, key)

    def test_availability_same_for_company_level_user(self):
        self.client.force_authenticate(user=self.admin)
        rows = self._availability(self.product)
        self.assertEqual(set(rows), {self.wh_own.pk, self.wh_other.pk})
        self.assertEqual(rows[self.wh_other.pk]["quantity"], "7.000")
        self.assertEqual(rows[self.wh_own.pk]["quantity"], "0")

    def test_availability_requires_a_product_of_the_company(self):
        for query in ("", "?product=abc", "?product=999999"):
            resp = self.client.get(f"/api/warehouses/warehouses/availability/{query}", format="json")
            self.assertEqual(resp.status_code, 400, (query, resp.content))
            self.assertIn("product", resp.data)

    # --- لا نقل مخزن إلى فرع آخر بعد وجود رصيد أو حركات ---

    def test_company_level_user_cannot_move_warehouse_with_stock(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.patch(
            f"/api/warehouses/warehouses/{self.wh_other.pk}/",
            {"branch": self.branch.pk},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("branch", resp.data)
        self.wh_other.refresh_from_db()
        self.assertEqual(self.wh_other.branch_id, self.branch2.pk)


class WarehouseTransferWriteScopeTests(TestCase):
    """عزل الفرع في أكشنات الكتابة على تحويل قائم، وحذف المسودة وحدها.

    مستخدم فرع الوجهة يرى التحويل (وجهته في فرعه) لكنه لا يُرحّله ولا
    يُلغيه ولا يحذفه: المصدر في فرع آخر، فترحيله يُخرج كمية من مخزن لا
    يملكه. والتحويل المرحّل أو الملغي لا يُحذف أصلًا.
    """

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_a2 = Warehouse.objects.create(company=self.company, branch=self.branch, code="A2", name="مخزن أ ٢")
        self.wh_b = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="B", name="مخزن ب", is_default=True
        )
        self.wh_b2 = Warehouse.objects.create(company=self.company, branch=self.branch2, code="B2", name="مخزن ب ٢")
        self.product = _product(self.company, "W-SCOPE-WRITE")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)
        _receive(self.company, self.branch2, self.product, 10, 50, warehouse=self.wh_b)
        roles = seed_default_roles(self.company)
        # مستخدم فرع الوجهة (الفرع الثاني) — هو من يرى التحويل بوجهته.
        self.limited = User.objects.create_user(
            username="branch_wh_write",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch2,
        )
        assign_role(self.limited, roles["accountant"], self.company, self.branch2)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)
        self.today = str(datetime.date.today())

    def _create_transfer(self, from_wh, to_wh, client=None, quantity="4"):
        client = client or self.admin_client
        resp = client.post(
            "/api/warehouses/transfers/",
            {
                "from_warehouse": from_wh.pk,
                "to_warehouse": to_wh.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_post_from_destination_branch_refused(self):
        # المصدر في الفرع الأول والوجهة في فرعي: مستخدم الفرع الثاني يرى
        # التحويل ولا يُرحّله.
        transfer = self._create_transfer(self.wh_a, self.wh_b)
        self.assertEqual(transfer["branch"], self.branch.pk)
        resp = self.client.post(f"/api/warehouses/transfers/{transfer['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(WarehouseTransfer.objects.get(pk=transfer["id"]).status, WarehouseTransfer.Status.DRAFT)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=self.product).quantity,
            Decimal("10"),
        )

    def test_cancel_from_destination_branch_refused(self):
        transfer = self._create_transfer(self.wh_a, self.wh_b)
        resp = self.client.post(f"/api/warehouses/transfers/{transfer['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(WarehouseTransfer.objects.get(pk=transfer["id"]).status, WarehouseTransfer.Status.DRAFT)

    def test_delete_from_destination_branch_refused(self):
        transfer = self._create_transfer(self.wh_a, self.wh_b)
        resp = self.client.delete(f"/api/warehouses/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(WarehouseTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_post_own_branch_transfer_still_works(self):
        transfer = self._create_transfer(self.wh_b, self.wh_b2, client=self.client)
        self.assertEqual(transfer["branch"], self.branch2.pk)
        resp = self.client.post(f"/api/warehouses/transfers/{transfer['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], WarehouseTransfer.Status.POSTED)

    def test_posted_transfer_cannot_be_deleted(self):
        transfer = self._create_transfer(self.wh_a, self.wh_a2)
        resp = self.admin_client.post(f"/api/warehouses/transfers/{transfer['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.admin_client.delete(f"/api/warehouses/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسودة", str(resp.data))
        self.assertTrue(WarehouseTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_cancelled_transfer_cannot_be_deleted(self):
        transfer = self._create_transfer(self.wh_a, self.wh_a2)
        resp = self.admin_client.post(f"/api/warehouses/transfers/{transfer['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.admin_client.delete(f"/api/warehouses/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(WarehouseTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_draft_delete_still_works(self):
        transfer = self._create_transfer(self.wh_a, self.wh_a2)
        resp = self.admin_client.delete(f"/api/warehouses/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(WarehouseTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_cancel_refuses_a_transfer_posted_by_a_concurrent_request(self):
        """الإلغاء يقفل صف التحويل ويقرأ حالته الحقيقية: نسخة قديمة (مسودة)
        بعد ترحيل متزامن تُرفض بدل إلغاء تحويل رُحّل للتو."""
        transfer = self._create_transfer(self.wh_a, self.wh_a2)
        stale = WarehouseTransfer.objects.get(pk=transfer["id"])
        WarehouseTransfer.objects.filter(pk=transfer["id"]).update(status=WarehouseTransfer.Status.POSTED)
        with self.assertRaisesMessage(ValueError, "المرحّل لا يُلغى"):
            cancel_warehouse_transfer(stale, created_by=self.admin)
        self.assertEqual(WarehouseTransfer.objects.get(pk=transfer["id"]).status, WarehouseTransfer.Status.POSTED)


class WarehouseDefaultFieldTests(TestCase):
    """is_default للقراءة فقط: تعيينه بأكشن set-default وحده."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")

    def test_is_default_rejected_on_create(self):
        # إرسال الحقل للقراءة فقط يُرفض برسالة صريحة (سياسة المسلسلات)
        # بدل أن يمرّ صامتًا ويعيّن افتراضيًا بلا أكشن set-default.
        resp = self.client.post(
            "/api/warehouses/warehouses/",
            {"code": "C", "name": "مخزن ج", "is_default": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_default", resp.data)
        self.assertFalse(Warehouse.objects.filter(company=self.company, code="C").exists())
        self.wh_a.refresh_from_db()
        self.assertTrue(self.wh_a.is_default)

    def test_is_default_rejected_on_patch(self):
        resp = self.client.patch(f"/api/warehouses/warehouses/{self.wh_b.pk}/", {"is_default": True}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_default", resp.data)
        self.wh_b.refresh_from_db()
        self.assertFalse(self.wh_b.is_default)
        self.wh_a.refresh_from_db()
        self.assertTrue(self.wh_a.is_default)

    def test_set_default_action_still_sets_the_default(self):
        resp = self.client.post(f"/api/warehouses/warehouses/{self.wh_b.pk}/set-default/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["is_default"])
        self.wh_a.refresh_from_db()
        self.assertFalse(self.wh_a.is_default)


class WarehouseTransferLineValidationTests(TestCase):
    """بند التحويل يُفحص عند حفظ المسودة: كمية موجبة، تشغيلة من نفس
    الصنف والشركة، وسيريالات بعدد الكمية — لا وقت الترحيل."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.product = _product(self.company, "W-LINE")
        self.other_product = _product(self.company, "W-LINE-2")
        self.serial_product = Product.objects.create(
            company=self.company,
            name="صنف بالسيريال",
            sku="W-LINE-SER",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        self.today = str(datetime.date.today())

    def _post_transfer(self, lines):
        return self.client.post(
            "/api/warehouses/transfers/",
            {
                "from_warehouse": self.wh_a.pk,
                "to_warehouse": self.wh_b.pk,
                "transfer_date": self.today,
                "lines": lines,
            },
            format="json",
        )

    def test_zero_quantity_refused(self):
        resp = self._post_transfer([{"product": self.product.pk, "quantity": "0"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(WarehouseTransfer.objects.filter(company=self.company).exists())

    def test_negative_quantity_refused(self):
        resp = self._post_transfer([{"product": self.product.pk, "quantity": "-2"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(WarehouseTransfer.objects.filter(company=self.company).exists())

    def test_batch_of_another_product_refused(self):
        batch = ProductBatch.objects.create(
            company=self.company, branch=self.branch, product=self.other_product, batch_number="B-OTHER"
        )
        resp = self._post_transfer([{"product": self.product.pk, "quantity": "1", "batch": batch.pk}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("batch", resp.data["lines"][0])
        self.assertFalse(WarehouseTransfer.objects.filter(company=self.company).exists())

    def test_serial_count_must_match_quantity(self):
        resp = self._post_transfer([{"product": self.serial_product.pk, "quantity": "2", "serial_numbers": ["S-1"]}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("serial_numbers", resp.data["lines"][0])

    def test_duplicate_serials_refused(self):
        resp = self._post_transfer(
            [{"product": self.serial_product.pk, "quantity": "2", "serial_numbers": ["S-1", "S-1"]}]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("serial_numbers", resp.data["lines"][0])

    def test_matching_serials_are_accepted(self):
        resp = self._post_transfer(
            [{"product": self.serial_product.pk, "quantity": "2", "serial_numbers": ["S-1", "S-2"]}]
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_database_refuses_zero_quantity(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="WT-ZERO",
            transfer_date=datetime.date.today(),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("0"))
