"""تقرير سيناريو الست سنوات للتجارة الخارجية (2026-12-22) — البنود الحرجة والعالية.

هذا الملف يغطي بندين أُصلحا في مسار الواجهة وحده (الخدمة كانت سليمة):
  - بند ٣: إنشاء شحنة/اعتماد مستندي من الشاشة كان 400 «الشركة: هذا الحقل مطلوب».
  - بند ١١: بيع الشحنة عبر API كان يُسقط الخصم والعملة وسعر الصرف صامتًا.
"""

from decimal import Decimal

from core.models import Currency
from retail.models import SalesInvoice
from warehouses.models import Warehouse

from .models import LetterOfCredit, Shipment
from .services import receive_shipment
from .tests import TradeBase

SHIPMENTS_URL = "/api/foreigntrade/shipments/"
CREDITS_URL = "/api/foreigntrade/letters-of-credit/"


class ShipmentCreateFromScreenTests(TradeBase):
    """الواجهة لا ترسل company — العرض يمرّرها في perform_create."""

    def _payload(self, **overrides):
        payload = {
            "supplier": self.supplier.pk,
            "reference": "شحنة من الشاشة",
            "origin_country": "الصين",
            "arrival_port": "الإسكندرية",
            "bill_of_lading_no": "BL-SCREEN",
            "shipping_date": "2026-12-01",
            "arrival_date": "2026-12-10",
            "exchange_rate": "50",
        }
        payload.update(overrides)
        return payload

    def test_shipment_create_without_company_succeeds(self):
        response = self.client.post(SHIPMENTS_URL, self._payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        shipment = Shipment.objects.get(pk=response.data["id"])
        self.assertEqual(shipment.company_id, self.company.pk)

    def test_shipment_create_without_supplier_also_succeeds(self):
        payload = self._payload()
        payload.pop("supplier")
        response = self.client.post(SHIPMENTS_URL, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(Shipment.objects.get(pk=response.data["id"]).supplier_id)

    def test_letter_of_credit_create_without_company_succeeds(self):
        payload = {
            "number": "LC-SCREEN-1",
            "bank_name": "بنك الاختبار",
            "amount": "1000",
            "open_date": "2026-12-01",
            "expiry_date": "2027-01-01",
        }
        response = self.client.post(CREDITS_URL, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        credit = LetterOfCredit.objects.get(pk=response.data["id"])
        self.assertEqual(credit.company_id, self.company.pk)


class ShipmentInvoiceFromApiTests(TradeBase):
    """خصم ١٠٠ على فاتورة من شحنة: كان يخرج صفرًا عبر الـAPI."""

    def setUp(self):
        super().setUp()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-API", name="مخزن الشحنة"
        )
        shipment = self.make_shipment()
        shipment.warehouse = self.warehouse
        shipment.save(update_fields=["warehouse"])
        self.shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self.line = self.shipment.lines.get()

    def _invoice(self, **overrides):
        payload = {
            "lines": [{"shipment_line": self.line.pk, "quantity": "10", "unit_price": "700"}],
            "customer": self.customer.pk,
        }
        payload.update(overrides)
        return self.client.post(
            f"{SHIPMENTS_URL}{self.shipment.pk}/create-invoice/", payload, format="json"
        )

    def test_discount_total_is_kept(self):
        response = self._invoice(discount_total="100")
        self.assertEqual(response.status_code, 201, response.data)
        invoice = SalesInvoice.objects.get(pk=response.data["id"])
        self.assertEqual(invoice.discount_total, Decimal("100.00"))
        self.assertEqual(invoice.total, Decimal("6900.00"))

    def test_currency_and_exchange_rate_are_kept(self):
        currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="Dollar", symbol="$")
        response = self._invoice(currency=currency.pk, exchange_rate="30")
        self.assertEqual(response.status_code, 201, response.data)
        invoice = SalesInvoice.objects.get(pk=response.data["id"])
        self.assertEqual(invoice.currency_id, currency.pk)
        self.assertEqual(invoice.exchange_rate, Decimal("30"))

    def test_foreign_currency_without_rate_is_refused_with_400(self):
        currency = Currency.objects.create(code="EUR", name_ar="يورو", name_en="Euro", symbol="E")
        response = self._invoice(currency=currency.pk)
        self.assertEqual(response.status_code, 400, response.data)

    def test_bad_discount_is_400_not_500(self):
        response = self._invoice(discount_total="abc")
        self.assertEqual(response.status_code, 400, response.data)
