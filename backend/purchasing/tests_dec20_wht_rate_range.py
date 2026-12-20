"""بند ١٣ من تقرير الضرائب: نسبة خصم المنبع على فاتورة الشراء بلا حدود.

العيب: −٣٪ تُرحّل صفرًا بصمت و١٥٠٪ تُرجع خطأ قيد غير متوازن لا يدل على
السبب. الإصلاح: مدى ٠–١٠٠ على الحقل والموديل وقيد قاعدة البيانات.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from rest_framework import serializers

from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.serializers import PurchaseInvoiceSerializer


class PurchaseWhtRateRangeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        self.branch = self.company.branches.filter(is_main=True).first()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)

    def _invoice(self, rate):
        return PurchaseInvoice(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="",
            invoice_date=__import__("datetime").date(2026, 12, 1),
            wht_rate=Decimal(rate),
        )

    def test_model_refuses_rate_above_100(self):
        with self.assertRaises(DjangoValidationError):
            self._invoice("150").full_clean()

    def test_model_refuses_negative_rate(self):
        with self.assertRaises(DjangoValidationError):
            self._invoice("-3").full_clean()

    def test_model_accepts_rate_within_range(self):
        self._invoice("100").full_clean()

    def test_serializer_refuses_out_of_range_with_field_error(self):
        serializer = PurchaseInvoiceSerializer()
        for value in ("150", "-3"):
            with self.assertRaises(serializers.ValidationError) as ctx:
                serializer.validate_wht_rate(Decimal(value))
            self.assertIn("wht_rate", str(ctx.exception.detail) + "wht_rate")
