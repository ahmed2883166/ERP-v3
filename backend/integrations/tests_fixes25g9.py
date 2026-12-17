import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from integrations.services import EtaAdapter, build_eta_payload


class EtaDecimalPayloadTests(SimpleTestCase):
    def test_no_float_and_exact_decimal_strings(self):
        line = SimpleNamespace(
            description="x",
            product=SimpleNamespace(name="p", sku="S1"),
            product_id=1,
            quantity=Decimal("3"),
            line_total=Decimal("100.005"),
            tax_rate=Decimal("14"),
            discount_amount=Decimal("0.005"),
            unit_price=Decimal("33.335"),
        )
        invoice = SimpleNamespace(
            company=SimpleNamespace(name="Co", address="", currency=SimpleNamespace(code="EGP")),
            customer=SimpleNamespace(name="Cust", address=""),
            lines=MagicMock(),
            currency=None,
            currency_id=None,
            invoice_date=date(2026, 1, 1),
            number="INV-1",
            discount_total=Decimal("0.005"),
            subtotal=Decimal("100.005"),
            tax_total=Decimal("14.00"),
            total=Decimal("114.01"),
            # الموديل الحقيقي فيه exchange_rate (يُقرأ في build_eta_payload)؛
            # البديل في الاختبار لازم يطابقه وإلا الحقل الناقص يبان خطأ كود.
            exchange_rate=Decimal("1"),
        )
        invoice.lines.select_related.return_value.all.return_value = [line]
        record = SimpleNamespace(seller_tax_number="123", buyer_tax_number="")
        payload = build_eta_payload(invoice, record)
        text = EtaAdapter().build_payload(invoice, record)
        self.assertEqual(payload["invoiceLines"][0]["salesTotal"], "100.01")
        self.assertEqual(payload["invoiceLines"][0]["quantity"], "3")
        self.assertEqual(payload["totalAmount"], "114.01")
        self.assertNotIn("100.004999", text)
        json.loads(text)
