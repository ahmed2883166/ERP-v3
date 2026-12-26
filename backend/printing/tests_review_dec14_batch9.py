"""مراجعة 14/12/2026 — الدفعة 9: فشل رمز QR لا يُطبع فاتورة إلكترونية بلا رمز."""

import datetime
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from printing.documents import _qr_for_sales_invoice


class _Company:
    def __init__(self, name):
        self.name = name
        self.tax_number = "123456789"
        # بلد له فاتورة إلكترونية: الرمز صار مشروطًا ببلد الشركة (16 ديسمبر).
        self.country = "EG"


class _Invoice:
    def __init__(self, name):
        self.company = _Company(name)
        self.invoice_date = datetime.date(2026, 12, 1)
        self.total = Decimal("100")
        self.tax_total = Decimal("14")
        self.number = "INV-1"
        # مستند صادر: المسودة لا تحمل رمزًا رسميًا (16 ديسمبر).
        self.status = "POSTED"


class QrFailureTests(TestCase):
    def test_qr_failure_is_loud_not_silently_empty(self):
        # اسم بائع أطول من حد TLV (255 بايت) كان يُبتلع فيُطبع المستند بلا رمز.
        with self.assertRaises(ValueError):
            _qr_for_sales_invoice(_Invoice("ط" * 300))

    def test_valid_invoice_still_builds_qr(self):
        self.assertTrue(_qr_for_sales_invoice(_Invoice("شركة")).startswith("data:image/svg+xml;base64,"))
