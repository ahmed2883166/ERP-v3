"""اختبارات انحدار لمراجعة الأمان الخارجية — البند SEC-03 في التجزئة.

بند المستند (بند فاتورة، بند أمر بيع) لا يحمل حقل company بنفسه، فكان
الفحص القديم يقرأ company_id على المرجع نفسه ولا يجده، فيمرّ بند من شركة
أخرى داخل مستند شركة. القيد الآن عبر company_lookups في
core.serializers.CompanyScopedRelatedFieldsMixin.
"""

from datetime import date

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.services import create_company_with_setup
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
)
from retail.serializers import DeliveryNoteLineSerializer, SalesReturnLineSerializer
from retail.tests import make_company


def request_for(user):
    """طلب DRF حقيقي (فيه query_params) حتى يمر التضييق من مسار الطلب نفسه."""
    request = Request(APIRequestFactory().post("/api/retail/sales-returns/"))
    request.user = user
    return request


class SalesReturnLineCompanyScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other = create_company_with_setup(name="شركة أخرى")
        cls.other_branch = cls.other.branches.filter(is_main=True).first()
        cls.request = request_for(cls.user)
        cls.own_product = Product.objects.create(company=cls.company, name="صنف الشركة", sku="OWN-1")
        cls.other_product = Product.objects.create(company=cls.other, name="صنف أخرى", sku="OTH-1")
        cls.other_invoice = SalesInvoice.objects.create(
            company=cls.other, branch=cls.other_branch, number="OTH-INV-1", invoice_date=date.today()
        )
        cls.other_line = SalesInvoiceLine.objects.create(
            invoice=cls.other_invoice, product=cls.other_product, quantity=1, unit_price=10
        )
        cls.own_invoice = SalesInvoice.objects.create(
            company=cls.company, branch=cls.branch, number="OWN-INV-1", invoice_date=date.today()
        )
        cls.own_line = SalesInvoiceLine.objects.create(
            invoice=cls.own_invoice, product=cls.own_product, quantity=1, unit_price=10
        )
        cls.sales_return = SalesReturn.objects.create(
            company=cls.company, branch=cls.branch, number="RET-1", return_date=date.today()
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.own_line.refresh_from_db()
        self.own_product.refresh_from_db()
        self.sales_return.refresh_from_db()

    def test_create_refuses_invoice_line_from_another_company(self):
        serializer = SalesReturnLineSerializer(
            data={
                "invoice_line": self.other_line.pk,
                "product": self.own_product.pk,
                "quantity": "1",
                "unit_price": "10",
            },
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice_line", serializer.errors)

    def test_update_refuses_invoice_line_from_another_company(self):
        line = SalesReturnLine.objects.create(
            sales_return=self.sales_return,
            product=self.own_product,
            invoice_line=self.own_line,
            quantity=1,
            unit_price=10,
        )
        serializer = SalesReturnLineSerializer(
            line,
            data={"invoice_line": self.other_line.pk},
            partial=True,
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice_line", serializer.errors)

    def test_own_company_invoice_line_still_accepted(self):
        """الحارس لا يمنع الصحيح: بند فاتورة الشركة نفسها يمرّ."""
        serializer = SalesReturnLineSerializer(
            data={
                "invoice_line": self.own_line.pk,
                "product": self.own_product.pk,
                "quantity": "1",
                "unit_price": "10",
            },
            context={"request": self.request},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)


class DeliveryNoteLineCompanyScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other = create_company_with_setup(name="شركة أخرى")
        cls.other_branch = cls.other.branches.filter(is_main=True).first()
        cls.request = request_for(cls.user)
        cls.own_product = Product.objects.create(company=cls.company, name="صنف", sku="OWN-2")
        cls.other_product = Product.objects.create(company=cls.other, name="صنف أخرى", sku="OTH-2")
        cls.other_order = SalesOrder.objects.create(
            company=cls.other, branch=cls.other_branch, number="OTH-SO-1", order_date=date.today()
        )
        cls.other_order_line = SalesOrderLine.objects.create(
            order=cls.other_order, product=cls.other_product, quantity=1, unit_price=10
        )

    def test_create_refuses_order_line_from_another_company(self):
        serializer = DeliveryNoteLineSerializer(
            data={"order_line": self.other_order_line.pk, "quantity": "1"},
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("order_line", serializer.errors)
