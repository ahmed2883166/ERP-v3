"""سجل تدقيق تحويلات المخازن: المسودة وتعديلها وحذفها وترحيلها وإلغاءها."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from retail.costing import receive_stock
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer


class WarehouseTransferAuditTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.warehouse_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="AUD-A", name="مخزن أ"
        )
        self.warehouse_b = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="AUD-B", name="مخزن ب"
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مخازن",
            sku="WA-1",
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
            source_type="test",
            source_id="WA-1-OPEN",
            warehouse=self.warehouse_a,
        )
        self.today = str(datetime.date.today())

    def _create_transfer(self, quantity="4"):
        resp = self.client.post(
            "/api/warehouses/transfers/",
            {
                "branch": self.branch.pk,
                "from_warehouse": self.warehouse_a.pk,
                "to_warehouse": self.warehouse_b.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_draft_create_logged(self):
        transfer = self._create_transfer("4")
        log = AuditLog.objects.get(resource_type="warehouse_transfer", action="create", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.label, transfer["number"])
        self.assertEqual(log.details["snapshot"]["from_warehouse"], self.warehouse_a.pk)
        self.assertEqual(log.details["lines"][0]["product"], self.product.pk)
        self.assertEqual(Decimal(log.details["lines"][0]["quantity"]), Decimal("4"))

    def test_draft_update_logs_old_and_new_quantity(self):
        transfer = self._create_transfer("4")
        resp = self.client.patch(
            f"/api/warehouses/transfers/{transfer['id']}/",
            {"lines": [{"product": self.product.pk, "quantity": "6"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="warehouse_transfer", action="update", object_id=transfer["id"])
        changes = {change["field"]: change for change in log.details["changes"]}
        field = f"بند «{self.product.name}» — الكمية"
        self.assertIn(field, changes)
        self.assertEqual(Decimal(changes[field]["old"]), Decimal("4"))
        self.assertEqual(Decimal(changes[field]["new"]), Decimal("6"))

    def test_draft_delete_logged(self):
        transfer = self._create_transfer("2")
        resp = self.client.delete(f"/api/warehouses/transfers/{transfer['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        log = AuditLog.objects.get(resource_type="warehouse_transfer", action="delete", object_id=transfer["id"])
        self.assertEqual(log.label, transfer["number"])
        self.assertFalse(WarehouseTransfer.objects.filter(pk=transfer["id"]).exists())

    def test_post_logged_with_quantities_and_value(self):
        transfer = self._create_transfer("4")
        resp = self.client.post(f"/api/warehouses/transfers/{transfer['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="warehouse_transfer", action="post", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details["snapshot"]["status"], WarehouseTransfer.Status.POSTED)
        self.assertEqual(Decimal(log.details["total_value"]), Decimal("200"))
        self.assertEqual(Decimal(log.details["lines"][0]["quantity"]), Decimal("4"))
        self.assertEqual(Decimal(log.details["lines"][0]["unit_cost"]), Decimal("50"))

    def test_cancel_logged(self):
        transfer = self._create_transfer("2")
        resp = self.client.post(f"/api/warehouses/transfers/{transfer['id']}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.get(resource_type="warehouse_transfer", action="cancel", object_id=transfer["id"])
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details["from_status"], WarehouseTransfer.Status.DRAFT)
