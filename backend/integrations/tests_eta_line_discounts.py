"""خصم مستوى المستند: سطور الحمولة تُبنى من صافي السطر بعد حصته.

الترويسة في الفاتورة تُحسب بـ`compute_doc_totals`: توزيع خصم المستند على
البنود بأكبر البواقي، ثم ضريبة كل بند على صافيه بعد حصته. بناء سطر ETA من
إجمالي السطر **قبل** الحصة كان يجعل ضريبة السطر أكبر من حصة الترويسة،
فتختلف الترويسة عن مجموع السطور وتُرفض الوثيقة (ETA Main Calculations:
`taxTotals = Sum(itemData[*].taxableItems)` — القاعدة 26).

الاختبارات هنا بلا أي mock: فاتورة حقيقية عبر الـAPI، ثم بناء الحمولة.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock

from .models import IntegrationSettings
from .services import _line_discount_shares, build_eta_payload, build_zatca_payload, ensure_record
from .tests import make_company


class DocumentDiscountBase(TestCase):
    country = "EG"
    currency = "EGP"
    authority = IntegrationSettings.Authority.ETA

    def setUp(self):
        self.company, self.branch, self.user, _approver = make_company(country=self.country, currency=self.currency)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="A1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("50"))
        self.product_b = Product.objects.create(
            company=self.company, name="صنف ب", sku="B1", purchase_price=Decimal("20"), sale_price=Decimal("50")
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product_b, quantity=Decimal("50"))
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        IntegrationSettings.objects.create(
            company=self.company,
            authority=self.authority,
            enabled=True,
            environment=IntegrationSettings.Environment.SANDBOX,
            tax_registration_number="300000000000003",
            client_id="cid",
            client_secret="secret",
            api_base_url="https://sandbox.example",
        )

    def _invoice(self, lines, *, discount="0", currency=None, exchange_rate=None, line_discount="0"):
        """كل سطر: (المنتج أو None، الكمية، السعر، النسبة)."""
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(timezone.localdate()),
            "discount_total": discount,
            "lines": [
                {
                    "product": (product or self.product).pk,
                    "quantity": quantity,
                    "price": price,
                    "tax_rate": tax_rate,
                    "discount_amount": line_discount,
                }
                for product, quantity, price, tax_rate in lines
            ],
        }
        if currency is not None:
            body["currency"] = currency.pk
            body["exchange_rate"] = exchange_rate
        response = self.api.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        invoice_id = response.data["id"]
        SalesInvoice.objects.filter(pk=invoice_id).update(status=SalesInvoice.Status.POSTED)
        return SalesInvoice.objects.get(pk=invoice_id)


class EtaLineDiscountTests(DocumentDiscountBase):
    def test_header_equals_lines_with_ten_percent_document_discount(self):
        invoice = self._invoice([(None, "1", "100", "14")], discount="10")
        self.assertEqual(invoice.discount_total, Decimal("10.00"))
        self.assertEqual(invoice.tax_total, Decimal("12.60"))

        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ETA)
        payload = build_eta_payload(invoice, record)

        line = payload["invoiceLines"][0]
        self.assertEqual(Decimal(line["salesTotal"]), Decimal("100.00"))
        self.assertEqual(Decimal(line["netTotal"]), Decimal("90.00"))
        self.assertEqual(Decimal(line["discount"]["amount"]), Decimal("10.00"))
        self.assertEqual(Decimal(line["taxableItems"][0]["amount"]), Decimal("12.60"))
        self.assertEqual(Decimal(line["total"]), Decimal("102.60"))

        # المساواة التي تطلبها ETA: الترويسة = مجموع السطور.
        self.assertEqual(Decimal(payload["taxTotals"][0]["amount"]), Decimal("12.60"))
        self.assertEqual(Decimal(payload["netAmount"]), Decimal("90.00"))
        self.assertEqual(Decimal(payload["totalAmount"]), Decimal("102.60"))

    def test_discount_distributed_over_multiple_lines_keeps_sums_equal(self):
        invoice = self._invoice([(None, "1", "100", "14"), (self.product_b, "1", "50", "14")], discount="15")
        self.assertEqual(invoice.discount_total, Decimal("15.00"))

        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ETA)
        payload = build_eta_payload(invoice, record)

        lines = payload["invoiceLines"]
        self.assertEqual(len(lines), 2)
        nets = [Decimal(row["netTotal"]) for row in lines]
        taxes = [Decimal(row["taxableItems"][0]["amount"]) for row in lines]
        discounts = [Decimal(row["discount"]["amount"]) for row in lines]

        # الحصص بنسبة كل بند: 10 و5 من أصل 15.
        self.assertEqual(discounts, [Decimal("10.00"), Decimal("5.00")])
        self.assertEqual(nets, [Decimal("90.00"), Decimal("45.00")])
        self.assertEqual(taxes, [Decimal("12.60"), Decimal("6.30")])
        self.assertEqual(sum(discounts), invoice.discount_total)
        self.assertEqual(sum(taxes), Decimal(payload["taxTotals"][0]["amount"]))
        self.assertEqual(sum(nets), Decimal(payload["netAmount"]))
        self.assertEqual(Decimal(payload["totalAmount"]), sum((Decimal(row["total"]) for row in lines), Decimal("0")))

    def test_without_document_discount_line_amounts_are_unchanged(self):
        invoice = self._invoice([(None, "2", "100", "14")])
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ETA)
        payload = build_eta_payload(invoice, record)

        line = payload["invoiceLines"][0]
        self.assertEqual(Decimal(line["salesTotal"]), Decimal("200.00"))
        self.assertEqual(Decimal(line["netTotal"]), Decimal("200.00"))
        self.assertEqual(Decimal(line["discount"]["amount"]), Decimal("0.00"))
        self.assertEqual(Decimal(line["taxableItems"][0]["amount"]), Decimal("28.00"))


class ZatcaDiscountRepresentationTests(DocumentDiscountBase):
    """ZATCA: الخصم يبقى على مستوى المستند، وضريبة المستند تُقرَّب عليه (§10)."""

    country = "SA"
    currency = "SAR"
    authority = IntegrationSettings.Authority.ZATCA

    def test_document_discount_stays_at_document_level(self):
        invoice = self._invoice([(None, "1", "100", "14")], discount="10")
        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
        xml = build_zatca_payload(invoice, record)

        self.assertIn('<cbc:AllowanceTotalAmount currencyID="SAR">10.00</cbc:AllowanceTotalAmount>', xml)
        self.assertIn('<cbc:TaxExclusiveAmount currencyID="SAR">90.00</cbc:TaxExclusiveAmount>', xml)
        # ضريبة المستند على أساسه بعد الخصم، لا مجموع سطور مقرّبة.
        self.assertIn('<cbc:TaxAmount currencyID="SAR">12.60</cbc:TaxAmount>', xml)


class ForeignCurrencyDiscountTests(DocumentDiscountBase):
    """فاتورة بعملة أجنبية: الحصة تُحسب بعملة البنود لا بالعملة الأساسية."""

    def setUp(self):
        super().setUp()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=timezone.localdate(), rate=Decimal("40")
        )

    def test_document_discount_uses_invoice_currency_shares(self):
        invoice = self._invoice([(None, "1", "100", "14")], discount="10", currency=self.usd, exchange_rate="40")
        # الخصم بعملة الفاتورة ١٠ دولار، وبالعملية الأساسية ٤٠٠ جنيه.
        self.assertEqual(invoice.discount_total_fc, Decimal("10.00"))
        self.assertEqual(invoice.discount_total, Decimal("400.00"))

        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ETA)
        payload = build_eta_payload(invoice, record)

        line = payload["invoiceLines"][0]
        self.assertEqual(Decimal(line["salesTotal"]), Decimal("100.00"))
        self.assertEqual(Decimal(line["discount"]["amount"]), Decimal("10.00"))
        self.assertEqual(Decimal(line["netTotal"]), Decimal("90.00"))
        self.assertEqual(Decimal(line["taxableItems"][0]["amount"]), Decimal("12.60"))
        # لا مبالغ سالبة: الحصة من عملة البنود لا من العملة الأساسية.
        for value in (line["netTotal"], line["total"], line["discount"]["amount"]):
            self.assertGreaterEqual(Decimal(value), Decimal("0"))
        self.assertEqual(Decimal(payload["taxTotals"][0]["amount"]), Decimal("12.60"))
        self.assertEqual(Decimal(payload["netAmount"]), Decimal("90.00"))


class LineAndDocumentDiscountTests(DocumentDiscountBase):
    """خصم بند + خصم مستند: لا يُخصم خصم البند مرتين على السطر."""

    def test_line_discount_is_not_double_counted(self):
        invoice = self._invoice([(None, "1", "100", "14")], discount="8", line_discount="20")
        self.assertEqual(invoice.subtotal, Decimal("80.00"))
        self.assertEqual(invoice.discount_total, Decimal("8.00"))

        record = ensure_record(invoice, authority=IntegrationSettings.Authority.ETA)
        payload = build_eta_payload(invoice, record)

        line = payload["invoiceLines"][0]
        # salesTotal صافٍ من خصم البند، والمعروض على السطر حصة خصم المستند فقط.
        self.assertEqual(Decimal(line["salesTotal"]), Decimal("80.00"))
        self.assertEqual(Decimal(line["itemsDiscount"]), Decimal("8.00"))
        self.assertEqual(Decimal(line["netTotal"]), Decimal("72.00"))
        self.assertEqual(Decimal(line["taxableItems"][0]["amount"]), Decimal("10.08"))
        self.assertEqual(Decimal(payload["taxTotals"][0]["amount"]), Decimal("10.08"))
        self.assertEqual(Decimal(payload["totalSalesAmount"]), Decimal("80.00"))
        self.assertEqual(Decimal(payload["netAmount"]), Decimal("72.00"))


class DiscountGuardTests(TestCase):
    """خصم أكبر من الإجمالي خطأ بيانات: يُرفض قبل بناء الحمولة."""

    def test_discount_above_subtotal_is_rejected(self):
        invoice = type("Inv", (), {"discount_total_fc": Decimal("150"), "discount_total": Decimal("150")})()
        lines = [
            type(
                "L",
                (),
                {"line_total": Decimal("100"), "discount_amount": Decimal("0"), "tax_rate": Decimal("14")},
            )()
        ]
        with self.assertRaises(ValueError):
            _line_discount_shares(invoice, lines)
