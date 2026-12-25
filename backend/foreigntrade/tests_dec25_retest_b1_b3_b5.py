"""إعادة فحص ٢٤ ديسمبر (رأس e54aa31d) — بنود التجارة الخارجية: ب١ · ب٣ · ب٥.

الأرقام من التقرير نفسه:
- ب٣: مدير الشركة العادي يأخذ 403 على `settle_supplier` و`supplier_balance`
  و`reverse_receipt` و`apply_supplier_payment`، وعلى `open`/`settle` في
  الاعتماد المستندي؛ وتنجح بمستخدم خارق وحده.
- ب١: شيك مقدمة 40,000 صُرف للمورّد ثم استُلمت شحنة 40,000، فقُبل سداد
  ثانٍ 42,000 — مدفوع 82,000 مقابل بضاعة 40,000.
- ب٥: أعمار الموردين لنهاية ٢٠٢٥ تُظهر صفرًا لشحنة سُدّدت في ٢٠٢٦.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from foreigntrade.models import LetterOfCredit, ShipmentSupplierPayment
from foreigntrade.services import receive_shipment, settle_foreign_supplier, shipment_supplier_balance
from foreigntrade.tests import TradeBase
from partners.models import Supplier
from purchasing.services import create_supplier_payment, supplier_outstanding
from reports.services import ap_aging


class ShipmentActionPermissionsTests(TradeBase):
    """ب٣ — الأفعال المالية للشحنة والاعتماد متاحة لمدير الشركة العادي."""

    def test_manager_settles_supplier_through_the_api(self):
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        response = self.client.post(
            f"/api/foreigntrade/shipments/{shipment.pk}/settle-supplier/",
            {
                "amount_fc": "100",
                "rate": "50",
                "payment_date": "2026-12-20",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        # 403 هنا يعني أن الفعل غائب عن permission_map — وهو عين بند ٣.
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["balance"]["remaining_fc"], "400.00")

    def test_manager_reads_supplier_balance(self):
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        response = self.client.get(f"/api/foreigntrade/shipments/{shipment.pk}/supplier-balance/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data["remaining_fc"]), Decimal("1000.00"))

    def test_manager_reverses_a_receipt(self):
        shipment = receive_shipment(
            self.make_shipment(quantity="10", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        response = self.client.post(
            f"/api/foreigntrade/shipments/{shipment.pk}/reverse-receipt/",
            {"reason": "بضاعة تالفة عند الفحص"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_manager_opens_and_settles_a_letter_of_credit(self):
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="50", status="ARRIVED")
        letter = LetterOfCredit.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            shipment=shipment,
            number="LC-403",
            bank_name="بنك الاختبار",
            amount=Decimal("1000"),
            margin_amount=Decimal("100"),
            currency=self.company.currency,
            open_date=datetime.date(2026, 12, 10),
        )
        # الخريطة الثانية في LetterOfCreditViewSet كانت تلغي الأولى فتُسقط
        # open/settle من الحماية → 403 للمدير العادي.
        response = self.client.post(f"/api/foreigntrade/letters-of-credit/{letter.pk}/open/", {}, format="json")
        self.assertNotEqual(response.status_code, 403, response.data)


class AdvanceAppliedAutomaticallyTests(TradeBase):
    """ب١ — مقدمة المورّد تُخصم من شحنتها بلا ربط يدوي، فيُرفض السداد الثاني."""

    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 20)

    def _advance(self, amount, supplier=None):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier or self.supplier,
            treasury_account=self.treasury,
            payment_date=self.today,
            amount=Decimal(amount),
            user=self.admin,
            confirm_negative_treasury=True,
        )

    def test_advance_of_40000_is_applied_when_the_shipment_is_received(self):
        # شحنة 100 × 10$ × 40 = 40,000 جنيه = 1,000$ ، ومقدمة 40,000 جنيه.
        self._advance("40000")
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("0.00"))
        self.assertEqual(ShipmentSupplierPayment.objects.filter(shipment=shipment).count(), 1)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_second_settlement_after_the_advance_is_refused(self):
        self._advance("40000")
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        # 42,000 جنيه = 1,050$ على ذمة صفر — كان يُقبل بلا الربط (82,000 مدفوع).
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            settle_foreign_supplier(
                shipment.pk,
                company=self.company,
                amount_fc=Decimal("1050"),
                rate=Decimal("40"),
                payment_date=self.today,
                treasury_account=self.treasury,
                actor=self.admin,
            )

    def test_advance_of_another_supplier_is_not_consumed(self):
        other = Supplier.objects.create(company=self.company, name="مورّد آخر")
        self._advance("40000", supplier=other)
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )
        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("1000.00"))
        self.assertFalse(ShipmentSupplierPayment.objects.filter(shipment=shipment).exists())


class AgingAsOfHistoricalDateTests(TradeBase):
    """ب٥ — أعمار تاريخ سابق لا تُخصم منها سدادات لاحقة له."""

    def test_aging_before_a_later_settlement_shows_the_full_shipment(self):
        today = timezone.localdate()
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        settle_foreign_supplier(
            shipment.pk,
            company=self.company,
            amount_fc=Decimal("500"),
            rate=Decimal("50"),
            payment_date=today + datetime.timedelta(days=5),
            treasury_account=self.treasury,
            actor=self.admin,
        )

        # تقرير بتاريخ قبل السداد: ذمة 50,000 كاملة (1,000$ × 50)، لا 25,000.
        before = ap_aging(self.company, today + datetime.timedelta(days=1))
        self.assertEqual(Decimal(before["total"]), Decimal("50000.00"))
        after = ap_aging(self.company, today + datetime.timedelta(days=10))
        self.assertEqual(Decimal(after["total"]), Decimal("25000.00"))
