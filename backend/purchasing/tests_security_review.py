"""اختبارات انحدار لمراجعة الأمان الخارجية — البند SEC-03 في المشتريات.

بند المستند لا يحمل company بنفسه (بند أمر شراء، بند فاتورة شراء، بند
استلام، بند عرض مورد)، فكان يمرّ من شركة إلى أخرى. القيد الآن عبر
company_lookups في core.serializers.CompanyScopedRelatedFieldsMixin.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from core.services import create_company_with_setup
from partners.models import Supplier
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from purchasing.serializers import (
    GoodsReceiptLineSerializer,
    PurchaseInvoiceLineSerializer,
    PurchaseReturnLineSerializer,
    SupplierQuoteLineSerializer,
)
from retail.models import Product
from retail.tests import make_company


def request_for(user):
    request = Request(APIRequestFactory().post("/api/purchasing/purchase-orders/"))
    request.user = user
    return request


class PurchaseDocumentLineScopeTests(TestCase):
    """سطور المستندات: مرجع من شركة أخرى يُرفض عند الإنشاء وعند التعديل."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other = create_company_with_setup(name="شركة أخرى")
        cls.other_branch = cls.other.branches.filter(is_main=True).first()
        cls.request = request_for(cls.user)
        cls.own_product = Product.objects.create(company=cls.company, name="صنف", sku="OWN-P1")
        cls.other_product = Product.objects.create(company=cls.other, name="صنف أخرى", sku="OTH-P1")
        cls.own_supplier = Supplier.objects.create(company=cls.company, name="مورد")
        cls.other_supplier = Supplier.objects.create(company=cls.other, name="مورد آخر")
        # أمر شراء في الشركة الأخرى + بنده
        cls.other_order = PurchaseOrder.objects.create(
            company=cls.other,
            branch=cls.other_branch,
            supplier=cls.other_supplier,
            number="OTH-PO-1",
            order_date=date.today(),
        )
        cls.other_order_line = PurchaseOrderLine.objects.create(
            order=cls.other_order, product=cls.other_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        # أمر شراء في شركتنا + بنده
        cls.own_order = PurchaseOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.own_supplier,
            number="OWN-PO-1",
            order_date=date.today(),
        )
        cls.own_order_line = PurchaseOrderLine.objects.create(
            order=cls.own_order, product=cls.own_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        # فاتورة شراء في الشركة الأخرى + بندها
        cls.other_invoice = PurchaseInvoice.objects.create(
            company=cls.other,
            branch=cls.other_branch,
            supplier=cls.other_supplier,
            number="OTH-PI-1",
            invoice_date=date.today(),
        )
        cls.other_invoice_line = PurchaseInvoiceLine.objects.create(
            invoice=cls.other_invoice, product=cls.other_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        cls.own_invoice = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.own_supplier,
            number="OWN-PI-1",
            invoice_date=date.today(),
        )
        cls.own_invoice_line = PurchaseInvoiceLine.objects.create(
            invoice=cls.own_invoice, product=cls.own_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        # طلب عرض سعر في الشركة الأخرى + بنده + عرض مورد وبنده
        cls.other_rfq = SupplierRFQ.objects.create(
            company=cls.other,
            branch=cls.other_branch,
            number="OTH-RFQ-1",
            title="طلب",
            rfq_date=date.today(),
        )
        cls.other_rfq_line = SupplierRFQLine.objects.create(rfq=cls.other_rfq, product=cls.other_product, quantity=1)
        cls.other_quote = SupplierQuote.objects.create(rfq=cls.other_rfq, supplier=cls.other_supplier)
        cls.other_quote_line = SupplierQuoteLine.objects.create(
            quote=cls.other_quote, rfq_line=cls.other_rfq_line, unit_price=Decimal("10")
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.own_invoice.refresh_from_db()
        self.own_invoice_line.refresh_from_db()
        self.own_order.refresh_from_db()
        self.own_order_line.refresh_from_db()
        self.own_product.refresh_from_db()
        self.own_supplier.refresh_from_db()

    def test_purchase_invoice_line_create_refuses_foreign_order_line(self):
        serializer = PurchaseInvoiceLineSerializer(
            data={
                "product": self.own_product.pk,
                "purchase_order_line": self.other_order_line.pk,
                "quantity": "1",
                "unit_cost": "10",
            },
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_order_line", serializer.errors)

    def test_purchase_invoice_line_update_refuses_foreign_order_line(self):
        line = PurchaseInvoiceLine.objects.create(
            invoice=self.own_invoice, product=self.own_product, quantity=Decimal("1"), unit_cost=Decimal("10")
        )
        serializer = PurchaseInvoiceLineSerializer(
            line,
            data={"purchase_order_line": self.other_order_line.pk},
            partial=True,
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_order_line", serializer.errors)

    def test_purchase_invoice_line_accepts_own_order_line(self):
        """الحارس لا يمنع الصحيح: بند أمر شراء الشركة نفسها يمرّ."""
        serializer = PurchaseInvoiceLineSerializer(
            data={
                "product": self.own_product.pk,
                "purchase_order_line": self.own_order_line.pk,
                "quantity": "1",
                "unit_cost": "10",
            },
            context={"request": self.request},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_goods_receipt_line_create_refuses_foreign_order_line(self):
        serializer = GoodsReceiptLineSerializer(
            data={"purchase_order_line": self.other_order_line.pk, "received_quantity": "1"},
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_order_line", serializer.errors)

    def test_goods_receipt_line_update_refuses_foreign_order_line(self):
        receipt = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.own_supplier,
            purchase_order=self.own_order,
            number="OWN-GRN-1",
            receipt_date=date.today(),
        )
        line = GoodsReceiptLine.objects.create(
            goods_receipt=receipt,
            purchase_order_line=self.own_order_line,
            product=self.own_product,
            received_quantity=Decimal("1"),
            unit_cost=10,
        )
        serializer = GoodsReceiptLineSerializer(
            line,
            data={"purchase_order_line": self.other_order_line.pk},
            partial=True,
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("purchase_order_line", serializer.errors)

    def test_purchase_return_line_create_refuses_foreign_invoice_line(self):
        serializer = PurchaseReturnLineSerializer(
            data={
                "product": self.own_product.pk,
                "invoice_line": self.other_invoice_line.pk,
                "quantity": "1",
                "unit_cost": "10",
            },
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice_line", serializer.errors)

    def test_purchase_return_line_update_refuses_foreign_invoice_line(self):
        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.own_supplier,
            number="OWN-PR-1",
            return_date=date.today(),
        )
        line = PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=self.own_product,
            invoice_line=self.own_invoice_line,
            quantity=Decimal("1"),
            unit_cost=Decimal("10"),
        )
        serializer = PurchaseReturnLineSerializer(
            line,
            data={"invoice_line": self.other_invoice_line.pk},
            partial=True,
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice_line", serializer.errors)

    def test_supplier_quote_line_refuses_foreign_rfq_line(self):
        serializer = SupplierQuoteLineSerializer(
            data={"rfq_line": self.other_rfq_line.pk, "unit_price": "10"},
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("rfq_line", serializer.errors)


class SupplierOutstandingCompanyScopeTests(TestCase):
    """مستحق مورّد واحد (FE-02): شركة الطلب وحدها.

    قبل الإصلاح كان الإجراء يقرأ ``company`` من الـquery string ويستعلم
    به بعد أن جرى فحص الصلاحية على شركة المستخدم، فأي حامل
    purchasing:view يقرأ رصيد مورّد شركة أخرى بتمرير رقمها.
    """

    @classmethod
    def setUpTestData(cls):
        from core.models import User
        from permissions.services import seed_default_roles

        cls.company, cls.branch, cls.user = make_company()
        cls.other = create_company_with_setup(name="شركة أخرى")
        cls.own_supplier = Supplier.objects.create(company=cls.company, name="مورّد")
        cls.other_supplier = Supplier.objects.create(company=cls.other, name="مورد آخر")
        roles = seed_default_roles(cls.company)
        cls.superuser = User.objects.create_superuser(username="root-scope", password="x")
        cls.roles = roles

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.superuser.refresh_from_db()

    def test_other_company_supplier_is_unreachable_through_company_param(self):
        resp = self.client.get(
            f"/api/purchasing/payments/outstanding/?supplier={self.other_supplier.pk}&company={self.other.pk}"
        )
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_own_supplier_returns_outstanding(self):
        resp = self.client.get(f"/api/purchasing/payments/outstanding/?supplier={self.own_supplier.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["outstanding"]), Decimal("0"))

    def test_superuser_is_refused_on_disabled_module_like_anyone(self):
        # module activation is a company licence, not a personal permission (deep review item 6/2)
        # مستندات المدفوعات صارت تُرخَّص بموديول الشراكات أيضًا، فالبوابة هنا
        # تُقاس على شاشة ما زالت مرخَّصة بموديول المشتريات وحده (فواتير الشراء).
        self.client.force_authenticate(user=self.superuser)
        resp = self.client.get(f"/api/purchasing/invoices/?company={self.other.pk}")
        self.assertEqual(resp.status_code, 403, resp.content)
