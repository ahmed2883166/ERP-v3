"""اختبارات الربط الفعلي — نقل وهمي، صفر شبكة.

كل نداء HTTP يمرّ عبر ``FakeTransport`` الذي يسجّل الطلبات ويرد بردود
مُعدّة سلفًا، فيُختبر التوقيع والحمولة والحالات وإعادة المحاولة بلا أي
اتصال بـETA أو ZATCA.
"""

from __future__ import annotations

import base64
import datetime
import json
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock

from . import crypto
from .clients import HttpResponse, Transport, TransportError, ZatcaClient
from .models import EInvoiceRecord, EInvoiceSubmission, IntegrationSettings
from .services import IntegrationUnavailable, process_submission, queue_submission
from .tests import make_company


class FakeTransport(Transport):
    """نقل وهمي: كل نداء يستهلك الرد التالي ويسجّل ما أُرسل بالحرف."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, *, body=None, headers=None):
        self.calls.append({"method": method, "url": url, "body": body, "headers": headers or {}})
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class TaxSubmissionBase(TestCase):
    authority = IntegrationSettings.Authority.ETA

    def setUp(self):
        self.company, self.branch, self.user, _approver = make_company(country="EG", currency="EGP")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.customer.tax_number = "987654321"
        self.customer.save(update_fields=["tax_number"])
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        self.cert_pem, self.key_pem = crypto.generate_test_certificate()
        self.settings = IntegrationSettings.objects.create(
            company=self.company,
            authority=self.authority,
            enabled=True,
            environment=IntegrationSettings.Environment.SANDBOX,
            tax_registration_number="300000000000003",
            client_id="cid",
            client_secret="secret",
            certificate=self.cert_pem,
            private_key=self.key_pem,
            api_base_url="https://sandbox.example",
        )

    def _posted_invoice(self):
        today = str(datetime.date.today())
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": today,
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "100", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        SalesInvoice.objects.filter(pk=invoice_id).update(status=SalesInvoice.Status.POSTED)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _submit(self, transport):
        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            submission = process_submission(submission)
        return (
            invoice,
            EInvoiceSubmission.objects.get(pk=submission.pk),
            EInvoiceRecord.objects.get(sales_invoice=invoice),
        )


class EtaSubmissionTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def test_eta_submission_seals_document_and_marks_accepted(self):
        transport = FakeTransport(
            [
                HttpResponse(200, {"access_token": "tok-123"}),
                HttpResponse(200, {"acceptedDocuments": [{"uuid": "ETA-UUID-1"}], "submissionId": "SUB-1"}),
            ]
        )
        _invoice, submission, record = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(record.status, EInvoiceRecord.Status.ACCEPTED)
        self.assertEqual(record.authority_reference, "ETA-UUID-1")
        self.assertIsNotNone(record.submitted_at)

        token_call, submit_call = transport.calls
        self.assertTrue(token_call["url"].endswith("/connect/token"))
        self.assertIn(b"grant_type=client_credentials", token_call["body"])
        self.assertEqual(submit_call["headers"]["Authorization"], "Bearer tok-123")
        sent = json.loads(submit_call["body"])
        self.assertEqual(sent["documents"][0]["internalID"], _invoice.number)
        # الختم الإلكتروني مرفق ومطابق للمستند المُرسل.
        seal = next(iter(sent["signatures"].values()))
        self.assertTrue(seal["algorithm"].endswith("-SHA256"))
        self.assertTrue(crypto.eta_verify_seal(sent["documents"][0], seal, self.cert_pem))

    def test_eta_rejection_marks_record_rejected_without_retry(self):
        transport = FakeTransport(
            [
                HttpResponse(200, {"access_token": "tok"}),
                HttpResponse(200, {"rejectedDocuments": [{"error": {"message": "رقم ضريبي غير صحيح"}}]}),
            ]
        )
        _invoice, submission, record = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.REJECTED)
        self.assertEqual(record.status, EInvoiceRecord.Status.REJECTED)
        self.assertIsNone(submission.next_retry_at)
        self.assertIn("رقم ضريبي غير صحيح", record.last_error)

    def test_eta_client_error_is_not_retried(self):
        transport = FakeTransport([TransportError("401", retryable=False, status_code=401)])
        _invoice, submission, _record = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertIsNone(submission.next_retry_at)

    def test_network_error_schedules_retry(self):
        transport = FakeTransport([TransportError("انقطاع الشبكة", retryable=True)])
        _invoice, submission, _record = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertIsNotNone(submission.next_retry_at)
        self.assertEqual(submission.attempts, 1)

    def test_missing_private_key_refuses_submission(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(private_key="")
        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        transport = FakeTransport([])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            submission = process_submission(submission)
        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertIn("المفتاح الخاص", submission.error)
        self.assertEqual(transport.calls, [])


class ZatcaSubmissionTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ZATCA

    def test_zatca_clearance_sends_signed_ubl(self):
        transport = FakeTransport([HttpResponse(200, {"clearanceStatus": "CLEARED", "requestID": "REQ-1"})])
        _invoice, submission, record = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(record.authority_reference, "REQ-1")

        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/invoices/clearance/single"))
        self.assertEqual(call["headers"]["Clearance-Status"], "1")
        self.assertTrue(call["headers"]["Authorization"].startswith("Basic "))
        sent = json.loads(call["body"])
        signed_xml = base64.b64decode(sent["invoice"]).decode("utf-8")
        self.assertIn("<ext:UBLExtensions ", signed_xml)
        self.assertIn("<xades:SignedProperties", signed_xml)
        self.assertIn("<ds:SignatureValue>", signed_xml)
        # بصمة الطلب = بصمة المستند قبل الختم.
        self.assertEqual(sent["invoiceHash"], crypto.zatca_invoice_hash(signed_xml))
        self.assertEqual(sent["uuid"], str(record.uuid))

    def test_zatca_validation_errors_mark_rejected(self):
        transport = FakeTransport(
            [
                HttpResponse(
                    200,
                    {
                        "clearanceStatus": "NOT_CLEARED",
                        "validationResults": {"errorMessages": [{"message": "الرقم الضريبي للبائع مفقود"}]},
                    },
                )
            ]
        )
        _invoice, submission, record = self._submit(transport)
        self.assertEqual(submission.status, EInvoiceSubmission.Status.REJECTED)
        self.assertIn("الرقم الضريبي", record.last_error)

    def test_compliance_csid_registration_returns_certificate(self):
        cert_pem, key_pem = crypto.generate_test_certificate(common_name="EGS-1")
        token = base64.b64encode(cert_pem.encode("utf-8")).decode("ascii")
        transport = FakeTransport(
            [HttpResponse(200, {"binarySecurityToken": token, "secret": "sec-1", "requestID": "R1"})]
        )
        from .clients import generate_csr

        csr = generate_csr(key_pem, common_name="EGS-1", organization="Admrail")
        client = ZatcaClient(self.settings, transport=transport)
        result = client.request_csid(csr, otp="123456", compliance=True)

        self.assertEqual(result["secret"], "sec-1")
        self.assertIn("BEGIN CERTIFICATE", result["certificate"])
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/compliance"))
        self.assertEqual(call["headers"]["OTP"], "123456")
        self.assertEqual(json.loads(call["body"])["csr"].count("-----"), 0)

    def test_b2c_invoice_reports_instead_of_clearing(self):
        record_invoice = self._posted_invoice()
        record_invoice.customer.tax_number = ""
        record_invoice.customer.save(update_fields=["tax_number"])
        submission = queue_submission(record_invoice)
        transport = FakeTransport([HttpResponse(200, {"reportingStatus": "REPORTED", "requestID": "REP-1"})])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            submission = process_submission(submission)
        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertTrue(transport.calls[0]["url"].endswith("/invoices/reporting/single"))


class MissingCredentialsTests(TestCase):
    def test_adapter_still_refuses_without_secrets(self):
        from .services import ADAPTERS

        adapter = ADAPTERS[IntegrationSettings.Authority.ETA]
        settings_obj = IntegrationSettings(client_id="cid", client_secret="sec")
        with self.assertRaises(IntegrationUnavailable):
            adapter.submit(settings_obj, "{}", None)


class CsidRegistrationEndpointTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ZATCA

    def _register(self, transport, payload=None):
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            return self.client.post(
                "/api/integrations/settings/register-csid/",
                payload if payload is not None else {"otp": "123456", "compliance": True},
                format="json",
            )

    def test_compliance_csid_is_stored_and_secrets_never_returned(self):
        token = base64.b64encode(self.cert_pem.encode("utf-8")).decode("ascii")
        transport = FakeTransport(
            [HttpResponse(200, {"binarySecurityToken": token, "secret": "sec-1", "requestID": "R1"})]
        )
        resp = self._register(transport)

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn("sec-1", str(resp.data))
        self.assertNotIn(token, str(resp.data))
        self.assertTrue(resp.data["has_certificate"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.client_secret, "sec-1")
        self.assertIn("BEGIN CERTIFICATE", self.settings.certificate)
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/compliance"))
        self.assertEqual(call["headers"]["OTP"], "123456")

    def test_production_request_authenticates_with_compliance_csid(self):
        token = base64.b64encode(self.cert_pem.encode("utf-8")).decode("ascii")
        transport = FakeTransport([HttpResponse(200, {"binarySecurityToken": token, "secret": "sec-2"})])
        resp = self._register(transport, {"otp": "654321", "compliance": False})
        self.assertEqual(resp.status_code, 200, resp.content)
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/production/csids"))
        self.assertTrue(call["headers"]["Authorization"].startswith("Basic "))

    def test_missing_otp_is_rejected_before_any_call(self):
        transport = FakeTransport([])
        resp = self._register(transport, {"compliance": True})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(transport.calls, [])

    def test_missing_private_key_is_rejected_before_any_call(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(private_key="")
        transport = FakeTransport([])
        resp = self._register(transport)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("المفتاح الخاص", str(resp.data))
        self.assertEqual(transport.calls, [])

    def test_egyptian_company_cannot_register_csid(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(authority=IntegrationSettings.Authority.ETA)
        transport = FakeTransport([])
        resp = self._register(transport)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(transport.calls, [])


class RetryCommandTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def test_command_processes_submission_whose_retry_is_due(self):
        from django.core.management import call_command
        from django.utils import timezone

        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        EInvoiceSubmission.objects.filter(pk=submission.pk).update(
            status=EInvoiceSubmission.Status.FAILED, next_retry_at=timezone.now() - datetime.timedelta(minutes=1)
        )
        transport = FakeTransport(
            [HttpResponse(200, {"access_token": "tok"}), HttpResponse(200, {"acceptedDocuments": [{"uuid": "U-2"}]})]
        )
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            call_command("process_einvoice_queue", verbosity=0)

        submission.refresh_from_db()
        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(submission.attempts, 1)

    def test_command_skips_failed_submission_without_retry_time(self):
        from django.core.management import call_command

        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        EInvoiceSubmission.objects.filter(pk=submission.pk).update(
            status=EInvoiceSubmission.Status.FAILED, next_retry_at=None
        )
        transport = FakeTransport([])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            call_command("process_einvoice_queue", verbosity=0)

        submission.refresh_from_db()
        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertEqual(transport.calls, [])

    def test_dry_run_sends_nothing(self):
        from django.core.management import call_command

        invoice = self._posted_invoice()
        queue_submission(invoice)
        transport = FakeTransport([])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            call_command("process_einvoice_queue", "--dry-run", verbosity=0)
        self.assertEqual(transport.calls, [])
