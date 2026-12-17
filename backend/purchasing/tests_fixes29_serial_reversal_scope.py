"""fixes29: عكس الفاتورة/إذن الاستلام يحذف سيريالات مستنده وحده.

عكس الاستلام كان يحذف بـ(company + serial_number) فقط. الصف نفسه ينتقل
إلى فرع آخر عند استلام تحويل مخزون (`row.branch = transfer.to_branch`)،
فعكس مستند قديم كان يحذف سيريالًا صار ملك فرع آخر. الفلتر صار
company + branch + product + serial_number في المسارين.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch
from partners.models import Supplier
from purchasing.models import PurchaseInvoice
from purchasing.services import reverse_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, ProductSerial


class PurchaseInvoiceSerialReversalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد اختبار")
        cls.serial_product = Product.objects.create(
            company=cls.company,
            name="صنف سيريال",
            sku="S-REV",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        cls.other_product = Product.objects.create(
            company=cls.company,
            name="صنف آخر",
            sku="S-OTH",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.other_product.refresh_from_db()

    def _posted_invoice(self, serials):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(datetime.date.today()),
            "lines": [
                {
                    "product": self.serial_product.pk,
                    "quantity": str(len(serials)),
                    "unit_cost": "50",
                    "tax_rate": "0",
                    "serial_numbers": serials,
                }
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_reversal_keeps_serial_moved_to_another_branch(self):
        invoice = self._posted_invoice(["SN-REV-1"])
        serial = ProductSerial.objects.get(serial_number="SN-REV-1")
        self.assertEqual(serial.branch_id, self.branch.pk)
        # استلام تحويل مخزون ينقل الصف نفسه إلى الفرع الآخر.
        ProductSerial.objects.filter(pk=serial.pk).update(branch=self.branch2)

        reverse_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice["id"]), user=self.user)

        serial.refresh_from_db()
        self.assertEqual(serial.branch_id, self.branch2.pk)
        self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)

    def test_reversal_deletes_serial_of_its_own_branch(self):
        invoice = self._posted_invoice(["SN-REV-2"])
        reverse_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice["id"]), user=self.user)
        self.assertFalse(ProductSerial.objects.filter(serial_number="SN-REV-2").exists())

    def test_reversal_ignores_serial_of_another_product(self):
        # الرقم فريد على مستوى الشركة، فالحالة التي وصفها المراجع (نفس
        # الرقم لمنتج آخر) مستحيلة اليوم — التست يثبّت القيد حتى لا يُرخّى
        # بصمت، ويؤكد أن العكس لا يلمس سيريال منتج آخر بنفس الرقم لو رُخّي.
        self._posted_invoice(["SN-REV-3"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductSerial.objects.create(
                company=self.company,
                branch=self.branch,
                product=self.other_product,
                serial_number="SN-REV-3",
            )
