"""بند MH-007 — اختيار المخزن/الموقع على فاتورة البيع ونقطة البيع من الـAPI.

قبل الإصلاح: الخدمة تقبل `warehouse`/`location` لكن الـAPI لا يمرّرهما،
فالصرف دائمًا من المخزن الافتراضي ولا طريقة لاختيار مخزن آخر من الشاشة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, SalesInvoiceLine, StockMovement
from retail.tests import make_company
from accounting.services import get_account
from treasury.models import TreasuryAccount
from warehouses.models import StorageLocation, Warehouse

BASE = "/api/retail/"


class DocumentWarehouseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.default_warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.other_warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="B", name="مخزن ب"
        )
        self.location = StorageLocation.objects.create(
            company=self.company, warehouse=self.other_warehouse, code="B-1", name="رف ب"
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="MH-007",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        for warehouse, source in ((self.default_warehouse, "wh-default"), (self.other_warehouse, "wh-b")):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=self.product,
                quantity=Decimal("10"),
                unit_cost=Decimal("10"),
                source_type="test",
                source_id=source,
                warehouse=warehouse,
            )

    def _invoice(self, quantity="2"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def _sale_movement(self):
        return (
            StockMovement.objects.filter(company=self.company, product=self.product, kind=StockMovement.Kind.SALE)
            .order_by("-id")
            .first()
        )

    def test_post_with_explicit_warehouse_draws_from_it(self):
        invoice = self._invoice()
        response = self.client.post(
            f"{BASE}invoices/{invoice.pk}/post/", {"warehouse": self.other_warehouse.pk}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(self._sale_movement().warehouse_id, self.other_warehouse.pk)

    def test_post_without_warehouse_keeps_default(self):
        invoice = self._invoice()
        response = self.client.post(f"{BASE}invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._sale_movement().warehouse_id, self.default_warehouse.pk)

    def test_location_selects_its_warehouse(self):
        invoice = self._invoice()
        response = self.client.post(f"{BASE}invoices/{invoice.pk}/post/", {"location": self.location.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        movement = self._sale_movement()
        self.assertEqual(movement.warehouse_id, self.other_warehouse.pk)
        self.assertEqual(movement.location_id, self.location.pk)

    def test_warehouse_of_another_branch_is_rejected(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        foreign = Warehouse.objects.create(company=self.company, branch=other_branch, code="X", name="مخزن فرع آخر")
        invoice = self._invoice()
        response = self.client.post(f"{BASE}invoices/{invoice.pk}/post/", {"warehouse": foreign.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)

    def test_unknown_warehouse_is_rejected(self):
        invoice = self._invoice()
        response = self.client.post(f"{BASE}invoices/{invoice.pk}/post/", {"warehouse": 999999}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_pos_sale_with_explicit_warehouse(self):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=cash)
        response = self.client.post(
            f"{BASE}pos-sale/",
            {
                "branch": self.branch.pk,
                "payment_method": "CASH",
                "treasury_account": cash.pk,
                "warehouse": self.other_warehouse.pk,
                "items": [{"product": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self._sale_movement().warehouse_id, self.other_warehouse.pk)
