"""اختبارات فلاتر الروابط العميقة التي تفتحها بطاقات لوحة التحكم.

?due=overdue على فواتير البيع/الشراء، ?due=soon على الشيكات، ?slow=90 على
المخزون — نفس تعريف عدّادات البطاقات، فلا يفتح الرابط قائمة بعدد مختلف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from cheques.models import Cheque
from core.clock import today as clock_today
from partners.models import Supplier
from partners.services import create_customer_with_opening
from purchasing.models import PurchaseInvoice
from retail.models import Product, SalesInvoice, Stock, StockMovement
from warehouses.models import Warehouse

from alerts.tests import make_company


class DueFilterTestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = clock_today()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="المخزن الرئيسي"
        )

    def invoice(self, customer, *, due, total="1000"):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            warehouse=self.warehouse,
            invoice_date=self.today - datetime.timedelta(days=40),
            due_date=due,
            status=SalesInvoice.Status.POSTED,
            total=Decimal(total),
        )


class SalesInvoiceDueFilterTests(DueFilterTestBase):
    def test_due_overdue_returns_only_overdue_invoices(self):
        customer = create_customer_with_opening(company=self.company, name="عميل فلتر", opening_balance=Decimal("0"))
        overdue = self.invoice(customer, due=self.today - datetime.timedelta(days=5))
        self.invoice(customer, due=self.today + datetime.timedelta(days=5))

        res = self.client.get("/api/retail/invoices/", {"due": "overdue"})
        self.assertEqual(res.status_code, 200)
        rows = res.data if isinstance(res.data, list) else res.data.get("results", [])
        self.assertEqual([row["id"] for row in rows], [overdue.pk])

    def test_without_due_filter_both_invoices_return(self):
        customer = create_customer_with_opening(company=self.company, name="عميل كل", opening_balance=Decimal("0"))
        self.invoice(customer, due=self.today - datetime.timedelta(days=5))
        self.invoice(customer, due=self.today + datetime.timedelta(days=5))
        res = self.client.get("/api/retail/invoices/")
        rows = res.data if isinstance(res.data, list) else res.data.get("results", [])
        self.assertEqual(len(rows), 2)


class PurchaseInvoiceDueFilterTests(DueFilterTestBase):
    def test_due_overdue_on_purchases(self):
        supplier = Supplier.objects.create(company=self.company, name="مورد فلتر")
        overdue = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today - datetime.timedelta(days=30),
            due_date=self.today - datetime.timedelta(days=2),
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("500"),
        )
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            invoice_date=self.today,
            due_date=self.today + datetime.timedelta(days=20),
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("700"),
        )
        res = self.client.get("/api/purchasing/invoices/", {"due": "overdue"})
        self.assertEqual(res.status_code, 200)
        rows = res.data if isinstance(res.data, list) else res.data.get("results", [])
        self.assertEqual([row["id"] for row in rows], [overdue.pk])


class ChequeSoonFilterTests(DueFilterTestBase):
    def test_due_soon_window_is_seven_days(self):
        for number, days in (("1", 3), ("2", 20)):
            Cheque.objects.create(
                company=self.company,
                branch=self.branch,
                kind=Cheque.Kind.RECEIVED,
                cheque_number=number,
                bank_name="بنك",
                amount=Decimal("1000"),
                issue_date=self.today,
                due_date=self.today + datetime.timedelta(days=days),
                status=Cheque.Status.PENDING,
            )
        res = self.client.get("/api/cheques/cheques/", {"due": "soon"})
        self.assertEqual(res.status_code, 200)
        rows = res.data if isinstance(res.data, list) else res.data.get("results", [])
        self.assertEqual([row["cheque_number"] for row in rows], ["1"])


class StockSlowFilterTests(DueFilterTestBase):
    def test_slow_filter_excludes_recent_movement(self):
        slow = Product.objects.create(
            company=self.company, name="صنف راكد", sku="SLOW-1", unit="قطعة", sale_price=Decimal("10")
        )
        moving = Product.objects.create(
            company=self.company, name="صنف متحرك", sku="MOVE-1", unit="قطعة", sale_price=Decimal("10")
        )
        for product in (slow, moving):
            Stock.objects.create(
                company=self.company,
                branch=self.branch,
                warehouse=self.warehouse,
                product=product,
                quantity=Decimal("5"),
            )
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=moving,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
            quantity=Decimal("5"),
            movement_date=self.today - datetime.timedelta(days=5),
        )
        res = self.client.get("/api/retail/stock/", {"slow": "90"})
        self.assertEqual(res.status_code, 200)
        rows = res.data if isinstance(res.data, list) else res.data.get("results", [])
        self.assertEqual({row["product_name"] for row in rows}, {"صنف راكد"})
