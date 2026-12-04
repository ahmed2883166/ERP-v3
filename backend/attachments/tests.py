"""اختبارات الحزمة (ب): المرفقات — الرفع/التنزيل مع نطاق الشركة والأنواع والحجم.
"""
import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from attachments.models import Attachment
from retail.models import Product
from retail.tests_bundle_b import BundleBBase


class AttachmentTests(BundleBBase):
    def _upload(self, model="retail.salesinvoice", object_id=None, name="doc.pdf",
                content=b"%PDF-fake", content_type="application/pdf"):
        upload = SimpleUploadedFile(name, content, content_type=content_type)
        return self.client.post(
            "/api/attachments/files/",
            {"model": model, "object_id": object_id, "file": upload},
            format="multipart")

    def test_upload_and_download_invoice_attachment(self):
        inv = self._post_invoice(qty="1")
        resp = self._upload(object_id=inv["id"])
        self.assertEqual(resp.status_code, 201, resp.content)
        att_id = resp.data["id"]
        resp = self.client.get(f"/api/attachments/files/{att_id}/download/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-fake")

    def test_list_filtered_by_document(self):
        inv = self._post_invoice(qty="1")
        self._upload(object_id=inv["id"])
        self._upload(object_id=inv["id"], name="other.pdf")
        resp = self.client.get(
            "/api/attachments/files/?model=retail.salesinvoice"
            f"&object_id={inv['id']}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 2)

    def test_upload_to_other_company_document_refused(self):
        # شركة ثانية بفاتورة خاصة بها — رفع مرفق عليها من الشركة الأولى مرفوض
        from accounting.services import seed_default_chart
        from core.services import create_company_with_setup
        from partners.services import create_customer_with_opening
        from retail.models import SalesInvoice, Stock
        other_company = create_company_with_setup(name="شركة أخرى")
        seed_default_chart(other_company)
        other_branch = other_company.branches.filter(is_main=True).first()
        customer = create_customer_with_opening(
            company=other_company, name="عميل آخر", opening_balance=0)
        product = Product.objects.create(
            company=other_company, name="صنف", sku="X1",
            purchase_price=Decimal("50"), sale_price=Decimal("100"),
            tax_rate=Decimal("0"))
        Stock.objects.create(
            company=other_company, branch=other_branch,
            product=product, quantity=Decimal("5"))
        inv = SalesInvoice.objects.create(
            company=other_company, branch=other_branch, customer=customer,
            number="INV-1", invoice_date=datetime.date.today(),
            payment_method="CREDIT")
        resp = self._upload(object_id=inv.pk)
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_disallowed_type_refused(self):
        inv = self._post_invoice(qty="1")
        resp = self._upload(object_id=inv["id"], name="run.exe",
                            content=b"MZ", content_type="application/octet-stream")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_oversize_refused(self):
        inv = self._post_invoice(qty="1")
        big = SimpleUploadedFile("big.pdf", b"x" * (10 * 1024 * 1024 + 1),
                                 content_type="application/pdf")
        resp = self.client.post(
            "/api/attachments/files/",
            {"model": "retail.salesinvoice", "object_id": inv["id"],
             "file": big},
            format="multipart")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_delete_attachment(self):
        inv = self._post_invoice(qty="1")
        resp = self._upload(object_id=inv["id"])
        att_id = resp.data["id"]
        resp = self.client.delete(f"/api/attachments/files/{att_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertEqual(Attachment.objects.count(), 0)
