"""اختبارات انحدار لمراجعة الأمان الخارجية — البند SEC-03 في المشتريات المتقدمة.

بند التكلفة الإضافية يشير إلى بند فاتورة شراء، وبند محضر استلام خدمة يشير
إلى بند أمر شراء — وكلاهما بلا حقل company، فكان يمرّ من شركة أخرى.
القيد الآن عبر company_lookups في CompanyScopedRelatedFieldsMixin.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.services import create_company_with_setup
from partners.models import Supplier
from procurement.serializers import LandedCostAllocationSerializer, PurchaseServiceAcceptanceLineSerializer
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine
from retail.models import Product
from retail.tests import make_company


def request_for(user):
    request = Request(APIRequestFactory().post("/api/procurement/landed-costs/"))
    request.user = user
    return request


class ProcurementLineScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other = create_company_with_setup(name="شركة أخرى")
        self.other_branch = self.other.branches.filter(is_main=True).first()
        self.request = request_for(self.user)

        self.own_product = Product.objects.create(company=self.company, name="صنف", sku="OWN-LC1")
        self.other_product = Product.objects.create(company=self.other, name="صنف أخرى", sku="OTH-LC1")
        self.other_supplier = Supplier.objects.create(company=self.other, name="مورد آخر")

        self.other_order = PurchaseOrder.objects.create(
            company=self.other,
            branch=self.other_branch,
            supplier=self.other_supplier,
            number="OTH-PO-9",
            order_date=date.today(),
        )
        self.other_order_line = PurchaseOrderLine.objects.create(
            order=self.other_order, product=self.other_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        self.other_invoice = PurchaseInvoice.objects.create(
            company=self.other,
            branch=self.other_branch,
            supplier=self.other_supplier,
            number="OTH-PI-9",
            invoice_date=date.today(),
        )
        self.other_invoice_line = PurchaseInvoiceLine.objects.create(
            invoice=self.other_invoice, product=self.other_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )

    def test_landed_cost_allocation_refuses_foreign_invoice_line(self):
        serializer = LandedCostAllocationSerializer(
            data={
                "invoice_line": self.other_invoice_line.pk,
                "product": self.own_product.pk,
                "allocated_amount": "10",
            },
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice_line", serializer.errors)

    def test_service_acceptance_line_refuses_foreign_order_line(self):
        serializer = PurchaseServiceAcceptanceLineSerializer(
            data={"purchase_order_line": self.other_order_line.pk, "quantity_accepted": "1"},
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_order_line", serializer.errors)
