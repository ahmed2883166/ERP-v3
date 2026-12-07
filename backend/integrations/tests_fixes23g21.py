"""fixes23 G21 (65/66): إرسال إلكتروني للمعتمدة/المرحّلة فقط،
وطلب إرسال نشط واحد لكل فاتورة."""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine

from .models import EInvoiceSubmission, IntegrationSettings
from .services import queue_submission
from .tests import make_company


class EInvoiceSubmissionGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company()
        IntegrationSettings.objects.create(
            company=self.company,
            authority=IntegrationSettings.Authority.ETA,
            enabled=True,
            client_id="cid",
            client_secret="secret",
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        self._seq = 0

    def _invoice(self, status):
        self._seq += 1
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{self._seq}",
            invoice_date=datetime.date.today(),
            status=status,
            subtotal=Decimal("200"),
            total=Decimal("200"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            line_total=Decimal("200"),
        )
        return invoice

    def test_only_approved_or_posted_can_queue(self):
        for status in (
            SalesInvoice.Status.DRAFT,
            SalesInvoice.Status.PENDING_APPROVAL,
            SalesInvoice.Status.REJECTED,
            SalesInvoice.Status.REVERSED,
        ):
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    queue_submission(self._invoice(status))
        self.assertEqual(EInvoiceSubmission.objects.count(), 0)
        approved = queue_submission(self._invoice(SalesInvoice.Status.APPROVED))
        self.assertEqual(approved.status, EInvoiceSubmission.Status.QUEUED)
        posted = queue_submission(self._invoice(SalesInvoice.Status.POSTED))
        self.assertEqual(posted.status, EInvoiceSubmission.Status.QUEUED)

    def test_duplicate_active_submission_refused_and_db_constraint(self):
        invoice = self._invoice(SalesInvoice.Status.POSTED)
        submission = queue_submission(invoice)
        with self.assertRaises(ValueError):
            queue_submission(invoice)
        self.assertEqual(EInvoiceSubmission.objects.filter(record=submission.record).count(), 1)
        # القيد الفريد الجزئي يمنع الإنشاء المباشر أيضًا.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EInvoiceSubmission.objects.create(record=submission.record)
        # الفاشل يسمح بطلب جديد (إعادة محاولة).
        submission.status = EInvoiceSubmission.Status.FAILED
        submission.save(update_fields=["status"])
        retry = queue_submission(invoice)
        self.assertNotEqual(retry.pk, submission.pk)
        self.assertEqual(EInvoiceSubmission.objects.filter(record=submission.record).count(), 2)
