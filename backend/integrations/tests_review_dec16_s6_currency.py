"""مراجعة 16 ديسمبر — القسم 6، البند 3 (75): حمولات ETA/ZATCA كانت تخلط
عملتين — البنود بعملة الفاتورة والترويسة بالإجماليات الأساسية — و
`amountEGP` كان يحمل سعر العملة الأجنبية كأنه جنيه.
"""

import datetime
from decimal import Decimal

from django.test import SimpleTestCase

from integrations.services import build_eta_payload, build_zatca_payload


class _Currency:
    def __init__(self, code):
        self.code = code


class _Company:
    name = "شركة"
    address = ""
    tax_number = "123456789"
    currency_id = 1
    currency = _Currency("EGP")


class _Customer:
    name = "عميل"
    address = ""
    tax_number = "987654321"


class _Product:
    sku = "SKU-1"
    name = "صنف"


class _Line:
    def __init__(self):
        self.description = ""
        self.product = _Product()
        self.product_id = 1
        self.quantity = Decimal("1")
        self.unit_price = Decimal("100")
        self.discount_amount = Decimal("0")
        self.tax_rate = Decimal("14")
        self.line_total = Decimal("100")


class _Lines:
    def select_related(self, *args):
        return self

    def all(self):
        return [_Line()]


class _Invoice:
    """فاتورة 100 USD بسعر 50: بند 100، ضريبة 14، إجمالي 114 USD
    والأساسي 5,000/700/5,700 EGP."""

    def __init__(self):
        self.company = _Company()
        self.customer = _Customer()
        self.lines = _Lines()
        self.currency = _Currency("USD")
        self.currency_id = 99
        self.exchange_rate = Decimal("50")
        self.number = "INV-FX-1"
        self.invoice_date = datetime.date(2026, 12, 16)
        self.subtotal = Decimal("5000")
        self.discount_total = Decimal("0")
        self.tax_total = Decimal("700")
        self.total = Decimal("5700")
        self.subtotal_fc = Decimal("100")
        self.discount_total_fc = Decimal("0")
        self.tax_total_fc = Decimal("14")
        self.total_fc = Decimal("114")


class _Record:
    seller_tax_number = "123456789"
    buyer_tax_number = "987654321"
    uuid = "00000000-0000-0000-0000-000000000001"


class ForeignCurrencyPayloadTests(SimpleTestCase):
    def test_eta_header_totals_are_in_the_invoice_currency(self):
        payload = build_eta_payload(_Invoice(), _Record())
        self.assertEqual(Decimal(str(payload["totalSalesAmount"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(payload["taxTotals"][0]["amount"])), Decimal("14.00"))
        self.assertEqual(Decimal(str(payload["totalAmount"])), Decimal("114.00"))
        # البند والترويسة على نفس العملة.
        self.assertEqual(Decimal(str(payload["invoiceLines"][0]["salesTotal"])), Decimal("100.00"))

    def test_eta_unit_value_egp_is_converted_to_the_base_currency(self):
        payload = build_eta_payload(_Invoice(), _Record())
        unit = payload["invoiceLines"][0]["unitValue"]
        self.assertEqual(unit["currencySold"], "USD")
        self.assertEqual(Decimal(str(unit["amountEGP"])), Decimal("5000.00"))

    def test_zatca_totals_are_in_the_document_currency(self):
        xml = build_zatca_payload(_Invoice(), _Record())
        self.assertIn("<cbc:DocumentCurrencyCode>USD</cbc:DocumentCurrencyCode>", xml)
        self.assertIn('<cbc:TaxInclusiveAmount currencyID="USD">114.00</cbc:TaxInclusiveAmount>', xml)
        self.assertIn('<cbc:LineExtensionAmount currencyID="USD">100.00</cbc:LineExtensionAmount>', xml)
        self.assertIn('<cbc:PayableAmount currencyID="USD">114.00</cbc:PayableAmount>', xml)
