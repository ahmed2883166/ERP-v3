"""ب٤٠ (ب24) — عقد خصم المستند على فاتورة شحنة بعملة أجنبية.

التقرير: «خصم 50 على بيع 20$×30=600 رُفض "الخصم أكبر من إجمالي البنود"».
أُعيد إنتاج السيناريو بنفس الأرقام على رأس 6402da02: الفاتورة تُنشأ 201،
والخصم 50 يُقرأ **بعملة الفاتورة** (50$ = 2,500 ج.م) لا بالجنيه — فلا رفض.
هذا التست يثبّت العقد الفعلي حتى لا يتغيّر بصمت.
"""

from decimal import Decimal

from core.models import Currency

from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase


class ShipmentInvoiceDiscountContractTests(TradeBase):
    def test_discount_is_read_in_the_invoice_currency(self):
        usd = Currency.objects.create(code="USD", name_ar="دولار أمريكي", symbol="$")
        shipment = self.make_shipment(quantity="30", unit_price="10", rate="50", status="ARRIVED")
        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        line = shipment.lines.first()

        response = self.client.post(
            f"/api/foreigntrade/shipments/{shipment.pk}/create-invoice/",
            {
                "customer": self.customer.pk,
                "invoice_date": "2026-12-20",
                "currency": usd.pk,
                "exchange_rate": "50",
                "discount_total": "50",
                "lines": [{"shipment_line": line.pk, "quantity": "30", "unit_price": "20"}],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        # 30 × 20$ = 600$ = 30,000 ج.م، والخصم 50$ = 2,500 ج.م.
        self.assertEqual(Decimal(response.data["subtotal_fc"]), Decimal("600.00"))
        self.assertEqual(Decimal(response.data["subtotal"]), Decimal("30000.00"))
        self.assertEqual(Decimal(response.data["discount_total_fc"]), Decimal("50.00"))
        self.assertEqual(Decimal(response.data["discount_total"]), Decimal("2500.00"))
        self.assertEqual(Decimal(response.data["total_fc"]), Decimal("550.00"))
        self.assertEqual(Decimal(response.data["total"]), Decimal("27500.00"))
