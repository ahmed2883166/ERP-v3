"""MH-007 (نصف الشراء) — مخزن الاستلام على فاتورة الشراء المباشرة.

قبل الإصلاح: فاتورة الشراء المباشرة (بلا إذن استلام) كانت تستلم دائمًا في
المخزن الافتراضي للفرع — لا حقل على المستند ولا طريق من الـAPI أو الشاشة،
فشركة بمخزنين لا تسجّل شراءً في الثاني (نصف البيع كان قد أُصلح).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse
from warehouses.services import ensure_default_warehouse

TODAY = datetime.date.today()


class PurchaseInvoiceWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد مخزن", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مستودع",
            sku="WH-PI-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
        )
        cls.default = ensure_default_warehouse(cls.company, cls.branch)
        cls.second = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="W2", name="المخزن الثاني", is_default=False
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self, warehouse=None, qty="4"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=TODAY,
            warehouse=warehouse,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal(qty), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        return invoice

    def _qty(self, warehouse):
        row = Stock.objects.filter(branch=self.branch, product=self.product, warehouse=warehouse).first()
        return row.quantity if row else Decimal("0")

    def test_posting_into_the_chosen_warehouse(self):
        invoice = self._invoice(self.second)
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(self._qty(self.second), Decimal("4"))
        self.assertEqual(self._qty(self.default), Decimal("0"))

    def test_without_warehouse_still_goes_to_the_default(self):
        invoice = self._invoice(None)
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(self._qty(self.default), Decimal("4"))
        self.assertEqual(self._qty(self.second), Decimal("0"))

    def test_warehouse_of_another_branch_is_refused(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        foreign = Warehouse.objects.create(
            company=self.company, branch=other_branch, code="W3", name="مخزن فرع آخر"
        )
        invoice = self._invoice(foreign)
        with self.assertRaisesMessage(ValueError, "فرع الفاتورة"):
            post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertEqual(self._qty(foreign), Decimal("0"))

    def test_api_accepts_warehouse_and_rejects_another_branch(self):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(TODAY),
            "warehouse": self.second.pk,
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "50", "tax_rate": "0"}],
        }
        created = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.data["warehouse"], self.second.pk)
        self.assertEqual(created.data["warehouse_name"], self.second.name)
        posted = self.client.post(f"/api/purchasing/invoices/{created.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(self._qty(self.second), Decimal("2"))

        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع ثالث")
        foreign = Warehouse.objects.create(
            company=self.company, branch=other_branch, code="W4", name="مخزن فرع ثالث"
        )
        body["warehouse"] = foreign.pk
        rejected = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertIn("warehouse", rejected.data)
