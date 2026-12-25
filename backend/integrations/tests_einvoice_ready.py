"""جاهزية الربط للتشغيل: متابعة حالة الإرسال، فحص الامتثال، وحالة الإعداد.

الثلاثة يجيبون على سؤال واحد: هل الربط يعمل فعلًا بعد أن يحط المستخدم
بيانات الهيئة؟ لا شبكة هنا إطلاقًا — كل نداء يمرّ عبر نقل وهمي.

المراجع الرسمية:
- حالة الإرسال عند ETA: GET /api/v1.0/documentsubmissions/{uuid}
  https://sdk.invoicing.eta.gov.eg/einvoicingapi/09-get-submission/
  (overallStatus: in progress/valid/partially valid/invalid، وحالة كل
  مستند: submitted/valid/invalid/rejected/cancelled)
- تفاصيل الفحص تُقرأ بعد انتهاء المعالجة فقط، وليس أثناءها:
  https://sdk.invoicing.eta.gov.eg/einvoicingapi/11-get-document-details/
  https://sdk.invoicing.eta.gov.eg/integrationpractices/ (Anti-patterns، البند 1)
- فحص الامتثال عند ZATCA: POST /compliance/invoices بشهادة الامتثال
  https://sandbox.zatca.gov.sa/IntegrationSandbox/preInvoice-api
"""

from __future__ import annotations

from unittest import mock

from django.utils import timezone

from .clients import HttpResponse, TransportError
from .models import EInvoiceRecord, EInvoiceSubmission, IntegrationSettings
from .services import refresh_submission_status, run_compliance_check
from .tests_tax_integration import FakeTransport, TaxSubmissionBase


def _token(value: str = "tok-1") -> HttpResponse:
    return HttpResponse(200, {"access_token": value, "token_type": "Bearer", "expires_in": 3600})


def _accepted(uuid: str, submission_id: str) -> HttpResponse:
    return HttpResponse(
        200,
        {
            "acceptedDocuments": [{"uuid": uuid, "status": "Submitted"}],
            "submissionId": submission_id,
        },
    )


class EtaStatusPollingTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def _submitted(self):
        invoice, submission, record = self._submit(FakeTransport([_token(), _accepted("DOC-1", "SUB-1")]))
        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        return invoice, submission, record

    def _refresh(self, responses):
        transport = FakeTransport(responses)
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            result = refresh_submission_status(EInvoiceSubmission.objects.get(pk=self.submission_pk))
        return result, transport

    def test_submission_keeps_authority_reference_for_polling(self):
        _invoice, submission, record = self._submitted()
        self.submission_pk = submission.pk
        # القبول يعني «قُبض للفحص»، والمعرّف يُحفظ لتُقرأ الحالة النهائية.
        self.assertEqual(submission.authority_submission_id, "SUB-1")
        self.assertEqual(submission.authority_status, "submitted")
        self.assertEqual(record.authority_status, "submitted")

    def test_valid_document_becomes_accepted(self):
        invoice, submission, _record = self._submitted()
        self.submission_pk = submission.pk
        result, transport = self._refresh(
            [
                HttpResponse(
                    200,
                    {
                        "uuid": "SUB-1",
                        "overallStatus": "valid",
                        "documentSummary": [{"internalId": invoice.number, "uuid": "DOC-1", "status": "valid"}],
                    },
                )
            ]
        )
        record = EInvoiceRecord.objects.get(pk=result.record_id)
        self.assertEqual(result.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(result.authority_status, "valid")
        self.assertEqual(record.status, EInvoiceRecord.Status.ACCEPTED)
        self.assertEqual(record.last_error, "")
        self.assertIsNotNone(result.status_checked_at)
        # الواجهة الرسمية للمتابعة هي Get Submission، لا واجهات المستندات.
        self.assertIn("/api/v1.0/documentsubmissions/SUB-1", transport.calls[0]["url"])
        self.assertEqual(transport.calls[0]["method"], "GET")

    def test_invalid_document_is_rejected_with_tax_authority_reason(self):
        invoice, submission, _record = self._submitted()
        self.submission_pk = submission.pk
        result, transport = self._refresh(
            [
                HttpResponse(
                    200,
                    {
                        "uuid": "SUB-1",
                        "overallStatus": "invalid",
                        "documentSummary": [{"internalId": invoice.number, "uuid": "DOC-1", "status": "invalid"}],
                    },
                ),
                HttpResponse(
                    200,
                    {
                        "uuid": "DOC-1",
                        "status": "invalid",
                        "validationResults": {
                            "status": "Invalid",
                            "validationSteps": [
                                {
                                    "name": "RINV-2",
                                    "status": "Invalid",
                                    "error": {"message": "رقم التسجيل الضريبي للمشتري غير صحيح."},
                                }
                            ],
                        },
                    },
                ),
            ]
        )
        record = EInvoiceRecord.objects.get(pk=result.record_id)
        self.assertEqual(result.status, EInvoiceSubmission.Status.REJECTED)
        self.assertEqual(record.status, EInvoiceRecord.Status.REJECTED)
        # السبب من الجهة نفسها، لا نص عام.
        self.assertIn("رقم التسجيل الضريبي للمشتري غير صحيح.", record.last_error)
        # التفاصيل تُطلب فقط بعد الحالة النهائية.
        self.assertIn("/api/v1.0/documents/DOC-1/details", transport.calls[1]["url"])

    def test_in_progress_keeps_status_and_never_claims_success(self):
        invoice, submission, _record = self._submitted()
        self.submission_pk = submission.pk
        result, _transport = self._refresh(
            [
                HttpResponse(
                    200,
                    {
                        "uuid": "SUB-1",
                        "overallStatus": "in progress",
                        "documentSummary": [{"internalId": invoice.number, "status": "submitted"}],
                    },
                )
            ]
        )
        self.assertEqual(result.authority_status, "submitted")
        self.assertEqual(result.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(EInvoiceRecord.objects.get(pk=result.record_id).status, EInvoiceRecord.Status.ACCEPTED)

    def test_refresh_without_submission_id_is_refused(self):
        _invoice, submission, _record = self._submitted()
        self.submission_pk = submission.pk
        EInvoiceSubmission.objects.filter(pk=submission.pk).update(authority_submission_id="")
        with self.assertRaisesMessage(ValueError, "لا يوجد معرّف إرسال"):
            self._refresh([])

    def test_transport_failure_propagates_without_status_change(self):
        _invoice, submission, _record = self._submitted()
        self.submission_pk = submission.pk
        with self.assertRaises(TransportError):
            self._refresh([TransportError("انقطاع", retryable=True)])
        self.assertEqual(EInvoiceSubmission.objects.get(pk=submission.pk).status, EInvoiceSubmission.Status.ACCEPTED)

    def test_refresh_endpoint_returns_authority_status(self):
        invoice, submission, _record = self._submitted()
        transport = FakeTransport(
            [
                HttpResponse(
                    200,
                    {
                        "uuid": "SUB-1",
                        "overallStatus": "valid",
                        "documentSummary": [{"internalId": invoice.number, "status": "valid"}],
                    },
                )
            ]
        )
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            response = self.client.post(f"/api/integrations/einvoice-submissions/{submission.pk}/refresh-status/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["authority_status"], "valid")


class ZatcaComplianceCheckTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ZATCA

    def _run(self, response):
        invoice = self._posted_invoice()
        transport = FakeTransport([response])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            settings_obj, result = run_compliance_check(self.company, invoice=invoice)
        return settings_obj, result, transport

    def test_passing_sample_marks_compliance_passed(self):
        settings_obj, result, transport = self._run(
            HttpResponse(
                200,
                {
                    "validationResults": {"status": "PASS", "warningMessages": [], "errorMessages": []},
                    "clearanceStatus": "CLEARED",
                },
            )
        )
        self.assertTrue(result["passed"])
        self.assertEqual(settings_obj.compliance_check_status, IntegrationSettings.ComplianceCheckStatus.PASSED)
        self.assertIsNotNone(settings_obj.compliance_checked_at)
        self.assertEqual(settings_obj.compliance_check_detail["status"], "PASS")
        # المسار الرسمي لفحص الامتثال، وبشهادة الامتثال.
        self.assertTrue(transport.calls[0]["url"].endswith("/compliance/invoices"))
        self.assertIn("Authorization", transport.calls[0]["headers"])

    def test_error_sample_stores_messages_and_fails(self):
        settings_obj, result, _transport = self._run(
            HttpResponse(
                400,
                {
                    "validationResults": {
                        "status": "ERROR",
                        "warningMessages": [],
                        "errorMessages": [
                            {
                                "code": "BR-KSA-37",
                                "category": "KSA",
                                "message": "The seller address building number must contain 4 digits.",
                            }
                        ],
                    }
                },
            )
        )
        self.assertFalse(result["passed"])
        self.assertEqual(settings_obj.compliance_check_status, IntegrationSettings.ComplianceCheckStatus.FAILED)
        self.assertEqual(settings_obj.compliance_check_detail["errors"][0]["code"], "BR-KSA-37")

    def test_warnings_pass_with_warning_status(self):
        settings_obj, _result, _transport = self._run(
            HttpResponse(
                200,
                {
                    "validationResults": {
                        "status": "PASS",
                        "warningMessages": [{"code": "BR-KSA-W-1", "message": "تحذير"}],
                        "errorMessages": [],
                    }
                },
            )
        )
        self.assertEqual(settings_obj.compliance_check_status, IntegrationSettings.ComplianceCheckStatus.WARNINGS)

    def test_production_environment_is_refused(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(
            environment=IntegrationSettings.Environment.PRODUCTION
        )
        with self.assertRaisesMessage(ValueError, "بيئة الاختبار فقط"):
            run_compliance_check(self.company)

    def test_eta_company_is_refused(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(authority=IntegrationSettings.Authority.ETA)
        with self.assertRaisesMessage(ValueError, "ZATCA"):
            run_compliance_check(self.company)


class SetupStateTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def _state(self):
        return IntegrationSettings.objects.get(pk=self.settings.pk)

    def test_eta_ready_when_all_credentials_present(self):
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.READY)

    def test_missing_private_key_is_incomplete_not_ready(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(private_key="")
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.INCOMPLETE)

    def test_disabled_link_is_disabled(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(enabled=False)
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.DISABLED)

    def test_zatca_production_without_production_csid_is_not_ready(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(
            authority=IntegrationSettings.Authority.ZATCA,
            environment=IntegrationSettings.Environment.PRODUCTION,
            csid_compliance_issued_at=timezone.now(),
        )
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.CSID_COMPLIANCE)
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(csid_production_issued_at=timezone.now())
        # شهادة الإنتاج وحدها لا تكفي: «جاهز» تشترط فحص العيّنة كمان.
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.CSID_COMPLIANCE)
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(
            compliance_check_status=IntegrationSettings.ComplianceCheckStatus.PASSED
        )
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.READY)

    def test_sandbox_without_compliance_check_is_not_ready(self):
        # بيئة الاختبار لا تُرخّص شارة «جاهز»: الشهادة موجودة والفحص لم يُجرَ.
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(
            authority=IntegrationSettings.Authority.ZATCA,
            environment=IntegrationSettings.Environment.SANDBOX,
            csid_compliance_issued_at=timezone.now(),
        )
        self.assertEqual(self._state().setup_state, IntegrationSettings.SetupState.CSID_COMPLIANCE)

    def test_settings_endpoint_lists_setup_steps(self):
        response = self.client.get(f"/api/integrations/settings/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        steps = {step["key"]: step for step in response.data["setup_steps"]}
        self.assertTrue(steps["credentials"]["done"])
        self.assertTrue(steps["private_key"]["done"])
        self.assertEqual(response.data["setup_state"], IntegrationSettings.SetupState.READY)

    def test_connection_test_reports_missing_credentials(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(client_secret="")
        response = self.client.post(f"/api/integrations/settings/test-connection/?company={self.company.pk}")
        self.assertEqual(response.status_code, 400)

    def test_connection_test_uses_identity_token_only(self):
        IntegrationSettings.objects.filter(pk=self.settings.pk).update(eta_access_token="", eta_token_expires_at=None)
        transport = FakeTransport([_token("fresh")])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            response = self.client.post(f"/api/integrations/settings/test-connection/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.data["ok"])
        self.assertTrue(transport.calls[0]["url"].endswith("/connect/token"))
