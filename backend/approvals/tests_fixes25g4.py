"""fixes25 G4: مبلغ الاعتماد لا يتجاوز قيمة المستند الفعلية."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request
from approvals.tests import make_company
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice

DOC = FinancialApprovalRequest.DocType
STATUS = FinancialApprovalRequest.Status


class RequestedAmountCapTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, _ = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-CAP",
            invoice_date=datetime.date.today(),
            total=Decimal("50000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_request_above_document_value_refused(self):
        with self.assertRaises(ValueError):
            create_approval_request(
                self.company,
                doc_type=DOC.PURCHASE_INVOICE,
                document_id=self.invoice.pk,
                user=self.user,
                reason="اعتماد",
                requested_amount="100000",
            )
        self.assertEqual(FinancialApprovalRequest.objects.count(), 0)
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "PURCHASE_INVOICE",
                "document_id": self.invoice.pk,
                "reason": "اعتماد",
                "requested_amount": "100000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_draft_update_above_document_value_refused(self):
        req = create_approval_request(
            self.company,
            doc_type=DOC.PURCHASE_INVOICE,
            document_id=self.invoice.pk,
            user=self.user,
            reason="اعتماد",
            requested_amount="50000",
        )
        resp = self.client.patch(
            f"/api/approvals/requests/{req.pk}/",
            {"requested_amount": "100000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.requested_amount, Decimal("50000.00"))

    def test_document_increase_after_approval_not_covered(self):
        req = create_approval_request(
            self.company,
            doc_type=DOC.PURCHASE_INVOICE,
            document_id=self.invoice.pk,
            user=self.user,
            reason="اعتماد",
            requested_amount="50000",
        )
        req.status = STATUS.APPROVED
        req.save(update_fields=["status"])
        # الفاتورة ترتفع بعد الاعتماد إلى 80,000: اعتماد 50,000 لا يغطيها.
        PurchaseInvoice.objects.filter(pk=self.invoice.pk).update(total=Decimal("80000"))
        self.invoice.refresh_from_db()
        self.invoice.status = PurchaseInvoice.Status.POSTED
        with self.assertRaises(ValueError):
            self.invoice.save(update_fields=["status"])
        self.invoice.refresh_from_db()
        self.assertNotEqual(self.invoice.status, PurchaseInvoice.Status.POSTED)
