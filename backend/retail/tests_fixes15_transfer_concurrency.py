"""fixes15: تزامن استلام تحويل المخازن — لا استلام مكرر لنفس الكمية."""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, Stock, StockTransfer, StockTransferLine, StockTransferReceipt
from retail.services import receive_stock_transfer, ship_stock_transfer
from retail.tests import make_company


class TransferReceiveConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_receives_same_quantity_one_wins(self):
        company, branch, user = make_company()
        branch2 = Branch.objects.create(company=company, name="فرع وجهة", is_main=False)
        product = Product.objects.create(
            company=company,
            name="صنف تزامن الاستلام",
            sku="FX15-RECV-CONC",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="fx15-recv-conc",
        )
        transfer = StockTransfer.objects.create(
            company=company,
            from_branch=branch,
            to_branch=branch2,
            number="TRF-FX15-CONC",
            transfer_date=datetime.date.today(),
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("10"))
        ship_stock_transfer(transfer, created_by=user)
        transfer.refresh_from_db()
        transit_pk = transfer.transit_warehouse_id

        barrier = threading.Barrier(2)
        results = []

        def worker():
            try:
                # كل خيط يقرأ نسخته قبل الحاجز كطلبين وصلا معًا.
                stale = StockTransfer.objects.get(pk=transfer.pk)
                barrier.wait(timeout=30)
                receive_stock_transfer(
                    stale,
                    lines_data=[{"transfer_line": line.pk, "quantity_received": "10"}],
                    receipt_date=datetime.date.today(),
                    created_by=user,
                )
                results.append("ok")
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(f"err:{exc}")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(sum(1 for r in results if r.startswith("err")), 1, results)
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED)
        self.assertEqual(line.received_quantity, Decimal("10"))
        self.assertEqual(StockTransferReceipt.objects.filter(transfer=transfer).count(), 1)
        # الوجهة الفعلية 10 بالضبط والعابر صفر — لا حركة مكررة.
        dest_qty = sum(
            (
                r.quantity
                for r in Stock.objects.filter(branch=branch2, product=product).exclude(warehouse_id=transit_pk)
            ),
            Decimal("0"),
        )
        transit_qty = sum(
            (r.quantity for r in Stock.objects.filter(branch=branch2, product=product, warehouse_id=transit_pk)),
            Decimal("0"),
        )
        self.assertEqual(dest_qty, Decimal("10"))
        self.assertEqual(transit_qty, Decimal("0"))
        self.assertEqual(
            sum((r.quantity for r in Stock.objects.filter(branch=branch, product=product)), Decimal("0")),
            Decimal("0"),
        )


class ExplicitWarehousePostTests(TransactionTestCase):
    serialized_rollback = True

    def test_explicit_invalid_warehouse_refused_never_defaults(self):
        from rest_framework.test import APIClient

        from core.services import create_company_with_setup
        from warehouses.models import Warehouse

        company, branch, user = make_company()
        branch2 = Branch.objects.create(company=company, name="فرع وجهة", is_main=False)
        product = Product.objects.create(
            company=company,
            name="صنف مخزن صريح",
            sku="FX15-WH",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="fx15-wh",
        )
        transfer = StockTransfer.objects.create(
            company=company,
            from_branch=branch,
            to_branch=branch2,
            number="TRF-FX15-WH",
            transfer_date=datetime.date.today(),
        )
        StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("10"))
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        foreign_wh = Warehouse.objects.create(
            company=other_company, branch=other_branch, code="F", name="مخزن أجنبي", is_default=True
        )
        wrong_branch_wh = Warehouse.objects.create(
            company=company, branch=branch2, code="W", name="مخزن فرع آخر", is_default=True
        )
        client = APIClient()
        client.force_authenticate(user=user)
        for payload in (
            {"from_warehouse": foreign_wh.pk},
            {"from_warehouse": wrong_branch_wh.pk},
            {"to_warehouse": 999999999},
        ):
            resp = client.post(f"/api/retail/transfers/{transfer.pk}/post/", payload, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
            transfer.refresh_from_db()
            self.assertEqual(transfer.status, StockTransfer.Status.DRAFT)
            self.assertEqual(
                sum((r.quantity for r in Stock.objects.filter(branch=branch, product=product)), Decimal("0")),
                Decimal("10"),
            )
            self.assertEqual(
                sum((r.quantity for r in Stock.objects.filter(branch=branch2, product=product)), Decimal("0")),
                Decimal("0"),
            )
