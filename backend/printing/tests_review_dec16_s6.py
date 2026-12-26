"""مراجعة 16 ديسمبر — القسم 6، البند 11 (83): رمز QR كان يُولَّد دائمًا
ومسمّى «ETA» بلا فحص بلد الشركة ولا جهة الربط ولا حالة المستند.

الممارسة القياسية: الرمز الرسمي (كختم المستند وترقيمه) يُولَد مع المستند
الصادر فقط، وتسميته تتبع جهة بلد الشركة.
"""

import datetime
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from printing.documents import _einvoice_qr


class _Company:
    def __init__(self, name="شركة", country="EG"):
        self.name = name
        self.tax_number = "123456789"
        self.country = country


class _Invoice:
    def __init__(self, country="EG", status="POSTED"):
        self.company = _Company(country=country)
        self.invoice_date = datetime.date(2026, 12, 16)
        self.total = Decimal("114")
        self.tax_total = Decimal("14")
        self.number = "INV-1"
        self.status = status


class EInvoiceQrGatingTests(TestCase):
    def test_posted_egyptian_invoice_gets_the_eta_qr(self):
        svg, note = _einvoice_qr(_Invoice(country="EG", status="POSTED"))
        self.assertTrue(svg.startswith("data:image/svg+xml;base64,"))
        self.assertIn("ETA", note)

    def test_saudi_invoice_is_labelled_zatca_not_eta(self):
        svg, note = _einvoice_qr(_Invoice(country="SA", status="POSTED"))
        self.assertTrue(svg.startswith("data:image/svg+xml;base64,"))
        self.assertIn("ZATCA", note)
        self.assertNotIn("ETA", note)

    def test_draft_invoice_gets_no_official_qr(self):
        self.assertEqual(_einvoice_qr(_Invoice(country="EG", status="DRAFT")), ("", ""))

    def test_cancelled_and_reversed_invoices_get_no_qr(self):
        for status in ("CANCELLED", "REVERSED", "REJECTED"):
            with self.subTest(status=status):
                self.assertEqual(_einvoice_qr(_Invoice(country="EG", status=status)), ("", ""))

    def test_country_without_einvoicing_gets_no_qr(self):
        self.assertEqual(_einvoice_qr(_Invoice(country="AE", status="POSTED")), ("", ""))
