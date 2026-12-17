"""مراجعة 16 ديسمبر — القسم 6، البند 4 (76): معاينة الفاتورة الإلكترونية.

قبل الإصلاح: `preview` بصلاحية `tax:view` كانت **تنشئ** سجلًا لمسودة،
وتكتب الجهة المطلوبة على سجل «مقبول» فتعيد توجيهه وتغيّر QR وهاش
الحمولة مع بقاء الحالة والمرجع، وجهة غير معروفة كانت ترمي KeyError (500).
"""

import datetime
import uuid
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from modules.services import activate_activity
from permissions.services import seed_default_roles
from retail.models import Product, SalesInvoice, Stock

from .models import EInvoiceRecord
from .services import get_settings
from .tests import make_company

PREVIEW_URL = "/api/integrations/einvoice-records/preview/"


class EInvoicePreviewIsReadOnlyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        activate_activity(self.company, "retail")
        seed_default_roles(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.invoice = self._invoice()
        settings_obj = get_settings(self.company)
        settings_obj.authority = "zatca"
        settings_obj.save(update_fields=["authority"])

    def _invoice(self, status=SalesInvoice.Status.POSTED):
        customer = self.company.customers.first()
        if customer is None:
            from partners.services import create_customer_with_opening

            customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku=f"P-{uuid.uuid4().hex[:8]}",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("10"))
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=f"INV-{uuid.uuid4().hex[:6]}",
            invoice_date=datetime.date(2026, 12, 16),
            payment_method="cash",
            status=status,
            subtotal=Decimal("100"),
            discount_total=Decimal("0"),
            tax_total=Decimal("14"),
            total=Decimal("114"),
            currency=self.company.currency,
            exchange_rate=Decimal("1"),
            subtotal_fc=Decimal("100"),
            discount_total_fc=Decimal("0"),
            tax_total_fc=Decimal("14"),
            total_fc=Decimal("114"),
        )
        return invoice

    def _preview(self, invoice, authority=None):
        payload = {"sales_invoice": invoice.pk}
        if authority is not None:
            payload["authority"] = authority
        return self.client.post(PREVIEW_URL, payload, format="json")

    def test_preview_of_a_draft_invoice_creates_no_record(self):
        draft = self._invoice(status=SalesInvoice.Status.DRAFT)
        resp = self._preview(draft, "zatca")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(EInvoiceRecord.objects.filter(sales_invoice=draft).exists())

    def test_unknown_authority_is_a_400_not_a_500(self):
        resp = self._preview(self.invoice, "bogus")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_preview_never_redirects_an_accepted_record(self):
        record = EInvoiceRecord.objects.create(
            company=self.company,
            sales_invoice=self.invoice,
            authority="zatca",
            status=EInvoiceRecord.Status.ACCEPTED,
            authority_reference="REF-1",
            qr_payload="OLD-QR",
        )
        resp = self._preview(self.invoice, "eta")
        self.assertEqual(resp.status_code, 400, resp.content)
        record.refresh_from_db()
        self.assertEqual(record.authority, "zatca")
        self.assertEqual(record.status, EInvoiceRecord.Status.ACCEPTED)
        self.assertEqual(record.authority_reference, "REF-1")
        self.assertEqual(record.qr_payload, "OLD-QR")

    def test_preview_of_an_existing_record_writes_nothing(self):
        record = EInvoiceRecord.objects.create(
            company=self.company, sales_invoice=self.invoice, authority="zatca", qr_payload="KEEP"
        )
        before = EInvoiceRecord.objects.get(pk=record.pk).payload_hash
        resp = self._preview(self.invoice)
        self.assertEqual(resp.status_code, 200, resp.content)
        record.refresh_from_db()
        self.assertEqual(record.payload_hash, before)
        self.assertEqual(record.qr_payload, "KEEP")
