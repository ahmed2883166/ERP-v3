"""fixes25 G10: بوابة الاعتماد داخل دوال الترحيل، تقرير Z، فحص
محتوى المرفقات بنيويًا، وتشفير أسرار التكاملات عند التخزين."""

import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.tests import make_company
from attachments.views import _content_matches_extension
from integrations.models import IntegrationSettings
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseOrder
from purchasing.services import approve_purchase_order, post_purchase_invoice
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesPayment, SalesReturn
from retail.services import post_sales_invoice, z_report
from treasury.models import TreasuryAccount

DOC = FinancialApprovalRequest.DocType
STATUS = FinancialApprovalRequest.Status


class Fixes25G10Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver, _ = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )

    def _pending(self, doc_type, document_id, amount):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=doc_type,
            document_id=document_id,
            document_number=str(document_id),
            requested_amount=Decimal(amount),
            reason="اختبار",
            status=STATUS.PENDING,
            requested_by=self.user,
        )

    def test_gate_inside_posting_functions_not_signal_only(self):
        product = Product.objects.create(
            company=self.company, name="خدمة", sku="S1", sale_price=Decimal("100"), is_service=True
        )
        inv = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-G10",
            invoice_date=self.today,
            status=SalesInvoice.Status.APPROVED,
            total=Decimal("100"),
        )
        SalesInvoiceLine.objects.create(invoice=inv, product=product, quantity=1, unit_price=Decimal("100"))
        self._pending(DOC.SALES_INVOICE, inv.pk, "100")
        with self.assertRaises(ValueError):
            post_sales_invoice(inv)

        pinv = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-G10",
            invoice_date=self.today,
            total=Decimal("200"),
        )
        self._pending(DOC.PURCHASE_INVOICE, pinv.pk, "200")
        with self.assertRaises(ValueError):
            post_purchase_invoice(pinv)

        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-G10",
            order_date=self.today,
            total=Decimal("300"),
            created_by=self.user,
        )
        self._pending(DOC.PURCHASE_ORDER, order.pk, "300")
        with self.assertRaises(ValueError):
            approve_purchase_order(order, user=self.approver)

    def test_z_report_bank_return_and_payment_date(self):
        yesterday = self.today - datetime.timedelta(days=1)
        old = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-OLD",
            invoice_date=yesterday,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("500"),
        )
        # دفعة اليوم على فاتورة أمس = نقدية اليوم؛ دفعة غدًا على فاتورة
        # اليوم ليست نقدية اليوم.
        SalesPayment.objects.create(
            invoice=old, treasury_account=self.cash, method="CASH", amount=Decimal("500"), payment_date=self.today
        )
        today_inv = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-TODAY",
            invoice_date=self.today,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("700"),
        )
        SalesPayment.objects.create(
            invoice=today_inv,
            treasury_account=self.cash,
            method="CASH",
            amount=Decimal("700"),
            payment_date=self.today + datetime.timedelta(days=1),
        )
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            number="SR-BANK",
            return_date=self.today,
            status=SalesReturn.Status.POSTED,
            total=Decimal("200"),
        )
        report = z_report(company=self.company, branch=self.branch, report_date=self.today)
        self.assertEqual(report["cash_total"], Decimal("500.00"))
        self.assertEqual(report["cash_returns"], Decimal("0.00"))
        self.assertEqual(report["net_cash"], Decimal("500.00"))

    def test_upload_content_structural_check(self):
        fake_pdf = SimpleUploadedFile("x.pdf", b"not a pdf", content_type="application/pdf")
        self.assertFalse(_content_matches_extension(fake_pdf, "pdf"))
        real_pdf = SimpleUploadedFile("x.pdf", b"%PDF-1.4 rest", content_type="application/pdf")
        self.assertTrue(_content_matches_extension(real_pdf, "pdf"))
        fake_xlsx = SimpleUploadedFile("x.xlsx", b"PK\x03\x04junk")
        self.assertFalse(_content_matches_extension(fake_xlsx, "xlsx"))

    def test_integration_secrets_encrypted_at_rest(self):
        settings_row = IntegrationSettings.objects.create(
            company=self.company, client_secret="s3cret-value", private_key="key-value"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT client_secret, private_key FROM integrations_integrationsettings WHERE id=%s",
                [settings_row.pk],
            )
            raw_secret, raw_key = cursor.fetchone()
        self.assertTrue(raw_secret.startswith("enc:v1:"))
        self.assertNotIn("s3cret-value", raw_secret)
        self.assertTrue(raw_key.startswith("enc:v1:"))
        settings_row.refresh_from_db()
        self.assertEqual(settings_row.client_secret, "s3cret-value")
        self.assertEqual(settings_row.private_key, "key-value")
