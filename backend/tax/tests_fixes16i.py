"""A2/A3: لقطة أكواد الإقرار عند التقديم وفرق المعاينة في التدقيق."""

import calendar
from decimal import Decimal

from django.test import TestCase

from audit.models import AuditLog
from tax.models import TaxCode
from tax.serializers import VatReturnSerializer
from tax.services import create_vat_return, seed_tax_codes, submit_vat_return, vat_return_code_breakdown
from tax.tests import VatReturnTests


class VatSnapshotAuditTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)
        self.start = self.today.replace(day=1)
        self.end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        self.code = seed_tax_codes(self.company).get(code="VAT-14")

    def test_snapshot_stored_and_read_after_code_edit(self):
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("0.00"))  # معاينة المسودة
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "1",
                    "unit_cost": "1000",
                    "tax_code": self.code.pk,
                }
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        rows = vat.code_breakdown_snapshot["input"]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "VAT-14")
        self.assertEqual(Decimal(rows[0]["rate"]), Decimal("14"))
        self.assertEqual(Decimal(rows[0]["tax"]), Decimal("140.00"))
        self.assertEqual(rows[0]["category"], TaxCode.Category.GENERAL)
        self.assertTrue(rows[0]["is_recoverable"])

        # تعديل بطاقة الكود بعد التقديم لا يغيّر قراءة الإقرار.
        TaxCode.objects.filter(pk=self.code.pk).update(
            rate=Decimal("5"), category=TaxCode.Category.SCHEDULE, is_recoverable=False
        )
        read_rows = vat_return_code_breakdown(vat)["input"]["rows"]
        self.assertEqual(Decimal(read_rows[0]["rate"]), Decimal("14"))
        self.assertEqual(read_rows[0]["category"], TaxCode.Category.GENERAL)
        self.assertTrue(read_rows[0]["is_recoverable"])
        self.assertEqual(VatReturnSerializer(vat).data["code_breakdown_snapshot"]["input"]["rows"][0]["code"], "VAT-14")

        # A3: المعاينة مقابل المقدَّم والفرق وسببه في سجل التدقيق.
        log = AuditLog.objects.filter(action="submit", resource_type="vat_return", object_id=str(vat.pk)).latest("id")
        self.assertEqual(Decimal(log.details["preview"]["net_payable"]), Decimal("0.00"))
        self.assertEqual(Decimal(log.details["submitted"]["net_payable"]), Decimal("-140.00"))
        self.assertEqual(Decimal(log.details["difference"]["net_payable"]), Decimal("-140.00"))
        self.assertEqual(Decimal(log.details["difference"]["input_tax"]), Decimal("140.00"))
        self.assertIn("فواتير مرحّلة", log.details["difference_reason"])
