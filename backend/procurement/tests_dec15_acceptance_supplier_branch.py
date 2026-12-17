"""استلام خدمة على أمر شراء بمورّد أو فرع مختلف — يُرفض في المسارات الثلاثة.

المسارات: الـserializer (إنشاء/تعديل)، خدمة الاعتماد، وبوابة فاتورة
الخدمة. الرفض في أي مسار يمنع اعتماد استلام لا يخص مورّد الأمر أو فرعه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from procurement.models import PurchaseServiceAcceptance
from procurement.services import accept_service_acceptance, require_service_acceptance
from procurement.tests_batch10_a6 import make_company
from purchasing.models import PurchaseInvoice, PurchaseOrder
from retail.models import Product


class ServiceAcceptanceSupplierBranchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد الأمر", opening_balance=0)
        cls.other_supplier = create_supplier_with_opening(company=cls.company, name="مورّد آخر", opening_balance=0)
        cls.other_branch = cls.company.branches.exclude(pk=cls.branch.pk).first()
        if cls.other_branch is None:
            cls.other_branch = cls.company.branches.create(name="فرع آخر", is_main=False)
        cls.product = Product.objects.create(
            company=cls.company, name="خدمة صيانة", sku="SB-1", purchase_price=Decimal("100"), is_service=True
        )
        cls.today = datetime.date.today()
        cls.order = PurchaseOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            order_date=cls.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        cls.pol = cls.order.lines.create(product=cls.product, quantity=Decimal("10"), unit_cost=Decimal("100"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.order.refresh_from_db()
        self.other_branch.refresh_from_db()
        self.other_supplier.refresh_from_db()
        self.pol.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _acceptance(self, supplier=None, branch=None, order=None):
        acc = PurchaseServiceAcceptance.objects.create(
            company=self.company,
            branch=branch or self.branch,
            supplier=supplier or self.supplier,
            purchase_order=order or self.order,
            acceptance_date=self.today,
        )
        acc.lines.create(purchase_order_line=self.pol, quantity_accepted=Decimal("5"))
        return acc

    def test_serializer_refuses_other_supplier_or_branch(self):
        body = {
            "branch": self.branch.pk,
            "supplier": self.other_supplier.pk,
            "purchase_order": self.order.pk,
            "acceptance_date": str(self.today),
            "lines": [{"purchase_order_line": self.pol.pk, "quantity_accepted": "5"}],
        }
        resp = self.client.post("/api/procurement/service-acceptances/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        body["supplier"] = self.supplier.pk
        body["branch"] = self.other_branch.pk
        resp = self.client.post("/api/procurement/service-acceptances/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_acceptance_service_refuses_other_supplier(self):
        acc = self._acceptance(supplier=self.other_supplier)
        with self.assertRaisesMessage(ValueError, "مورد الاستلام لا يطابق مورد أمر الشراء"):
            accept_service_acceptance(acc, user=self.user)
        acc.refresh_from_db()
        self.assertEqual(acc.status, PurchaseServiceAcceptance.Status.DRAFT)

    def test_acceptance_service_refuses_other_branch(self):
        acc = self._acceptance(branch=self.other_branch)
        with self.assertRaisesMessage(ValueError, "فرع الاستلام لا يطابق فرع أمر الشراء"):
            accept_service_acceptance(acc, user=self.user)

    def test_invoice_gate_refuses_acceptance_of_another_supplier(self):
        # استلام مورّد آخر أُنشئ قبل الفحص (بيانات قديمة) — البوابة ترفضه.
        acc = self._acceptance(supplier=self.other_supplier)
        PurchaseServiceAcceptance.objects.filter(pk=acc.pk).update(status=PurchaseServiceAcceptance.Status.ACCEPTED)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=self.pol,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "لمورّد مختلف"):
            require_service_acceptance(invoice)
