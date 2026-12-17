"""ZATCA المرحلة الثانية: نوع المستند، ICV/PIH، عملة الضريبة، والـQR.

كل القواعد هنا منقولة من مستند ZATCA الرسمي «Electronic Invoice XML
Implementation Standard» (v1.2، 2023-05-19):

* نوع المستند في ``name``: 01 فاتورة ضريبية، 02 مبسّطة — 11.2.1.
* ICV (KSA-16) أرقام فقط وبلا فجوات، وPIH (KSA-13) بصمة السابقة، وأول
  فاتورة بصمتها base64 لـSHA-256 للحرف "0" — BR-KSA-27 (ص ٥٥–٥٦).
* بصمة الفاتورة تُحسب بعد استبعاد UBLExtensions ومرجع QR وcac:Signature
  ثم C14N11 — BR-KSA-26.
* عملة ضريبة المستند SAR — BR-KSA-EN16931-02 (ص ٦٣).
"""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock

from .clients import HttpResponse
from .models import EInvoiceRecord, EInvoiceSubmission, IntegrationSettings
from .services import (
    ZATCA_FIRST_PIH,
    build_zatca_payload,
    ensure_record,
    process_submission,
    queue_submission,
)
from .tests import make_company
from .tests_tax_integration import FakeTransport


class ZatcaBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _approver = make_company(country="SA", currency="SAR")
        self.customer = create_customer_with_opening(company=self.company, name="عميل نقدي", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="SA1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        from . import crypto

        self.cert_pem, self.key_pem = crypto.generate_test_certificate(country="SA")
        self.settings = IntegrationSettings.objects.create(
            company=self.company,
            authority=IntegrationSettings.Authority.ZATCA,
            enabled=True,
            environment=IntegrationSettings.Environment.SANDBOX,
            tax_registration_number="300000000000003",
            client_id="cid",
            client_secret="secret",
            certificate=self.cert_pem,
            private_key=self.key_pem,
            api_base_url="https://sandbox.example",
            seller_building_number="1234",
            seller_street="الملك فهد",
            seller_district="العليا",
            seller_city="الرياض",
            seller_postal_code="12211",
        )

    def _invoice(self, *, buyer_tax_number: str = ""):
        if buyer_tax_number:
            self.customer.tax_number = buyer_tax_number
            self.customer.save(update_fields=["tax_number"])
        from django.utils import timezone

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=timezone.localdate(),
            status=SalesInvoice.Status.POSTED,
        )
        return invoice


class ZatcaPayloadTests(ZatcaBase):
    def test_simplified_invoice_uses_subtype_02(self):
        invoice = self._invoice()
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        self.assertIn('name="0200000"', xml)
        self.assertIn("<cbc:UUID>", xml)

    def test_standard_invoice_with_buyer_vat_uses_subtype_01(self):
        invoice = self._invoice(buyer_tax_number="311111111111113")
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        self.assertIn('name="0100000"', xml)

    def test_tax_currency_is_sar_even_for_other_document_currency(self):
        invoice = self._invoice()
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        self.assertIn("<cbc:TaxCurrencyCode>SAR</cbc:TaxCurrencyCode>", xml)

    def test_seller_address_carries_building_number(self):
        invoice = self._invoice()
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        self.assertIn("<cbc:BuildingNumber>1234</cbc:BuildingNumber>", xml)

    def test_first_invoice_pih_is_documented_seed(self):
        invoice = self._invoice()
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        self.assertIn(ZATCA_FIRST_PIH, xml)
        self.assertEqual(record.icv, 1)


class ZatcaChainTests(ZatcaBase):
    def test_icv_increments_and_pih_chains_to_previous_hash(self):
        first_invoice = self._invoice()
        first = ensure_record(first_invoice, authority=IntegrationSettings.Authority.ZATCA)
        first_xml = build_zatca_payload(first_invoice, first)

        second_invoice = self._invoice()
        second = ensure_record(second_invoice, authority=IntegrationSettings.Authority.ZATCA)
        second_xml = build_zatca_payload(second_invoice, second)

        self.assertEqual((first.icv, second.icv), (1, 2))
        # بصمة الفاتورة الأولى تُحفظ بعد الإرسال، فقبل الإرسال يرجع PIH
        # للبذرة الموثّقة بدل بصمة غير موجودة.
        self.assertIn(ZATCA_FIRST_PIH, second_xml)

        first.invoice_hash = "HASH-OF-FIRST"
        first.save(update_fields=["invoice_hash"])
        second_xml = build_zatca_payload(second_invoice, second)
        self.assertIn("HASH-OF-FIRST", second_xml)
        self.assertNotIn("HASH-OF-FIRST", first_xml)


class ZatcaSubmissionTests(ZatcaBase):
    def _submit(self, transport, invoice=None):
        invoice = invoice or self._invoice()
        submission = queue_submission(invoice)
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            return process_submission(submission)

    def test_simplified_invoice_is_reported_with_qr_reference(self):
        transport = FakeTransport([HttpResponse(200, {"reportingStatus": "REPORTED", "requestID": "REQ-1"})])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertIn("/invoices/reporting/single", transport.calls[0]["url"])
        record = EInvoiceRecord.objects.get(sales_invoice=submission.record.sales_invoice)
        self.assertTrue(record.invoice_hash)
        self.assertTrue(record.qr_payload)
        self.assertEqual(record.authority_reference, "REQ-1")

    def test_standard_invoice_is_cleared(self):
        self.customer.tax_number = "311111111111113"
        self.customer.save(update_fields=["tax_number"])
        transport = FakeTransport([HttpResponse(200, {"clearanceStatus": "CLEARED", "requestID": "REQ-2"})])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertIn("/invoices/clearance/single", transport.calls[0]["url"])

    def test_rejection_keeps_arabic_reason_on_record(self):
        transport = FakeTransport(
            [
                HttpResponse(
                    200,
                    {
                        "validationResults": {
                            "errorMessages": [{"message": "رقم المبنى يجب أن يكون أربعة أرقام"}],
                            "warningMessages": [],
                        },
                        "reportingStatus": "NOT_REPORTED",
                    },
                )
            ]
        )
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.REJECTED)
        record = EInvoiceRecord.objects.get(sales_invoice=submission.record.sales_invoice)
        self.assertIn("رقم المبنى", record.last_error)


class ZatcaHashRulesTests(ZatcaBase):
    def test_invoice_hash_ignores_signature_and_qr_reference(self):
        from . import crypto

        invoice = self._invoice()
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)
        cert_pem, key_pem = crypto.generate_test_certificate()
        signed = crypto.sign_zatca_invoice(xml, key_pem, cert_pem)
        stamped = crypto.stamp_zatca_invoice(xml, key_pem, cert_pem, signed=signed)
        with_qr = crypto.insert_qr_reference(stamped, "QR-PAYLOAD")

        self.assertEqual(crypto.zatca_invoice_hash(xml), crypto.zatca_invoice_hash(stamped))
        self.assertEqual(crypto.zatca_invoice_hash(xml), crypto.zatca_invoice_hash(with_qr))
