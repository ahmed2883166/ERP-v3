"""بند ١ و١٢ (حرج/متوسط) — مقدمة/شيك مورّد يُحتسب سدادًا لشحنة الاستيراد.

السيناريو من تقرير التجارة الخارجية (2026-12-22): شيك مقدمة 40,000 صُرف
للمورّد الأجنبي، ثم استُلمت شحنة 40,000 فأقفل الدفتر 2000، لكن متبقي
الشحنة ظل كاملًا فقُبل سداد ثانٍ 42,000 — مدفوع 82,000 مقابل بضاعة 40,000.

الإصلاح: ربط دفعة المورّد القائمة (مقدمة/شيك على الحساب) بالشحنة بلا قيد
جديد، فيُخصم مبلغها من متبقيها ويرفض حارس السداد أي سداد فوق المتبقي.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import (
    apply_supplier_payment_to_shipment,
    receive_shipment,
    settle_foreign_supplier,
    shipment_supplier_balance,
)
from foreigntrade.tests import TradeBase, _balances
from partners.models import Supplier
from purchasing.services import create_supplier_payment


class SupplierAdvanceOnShipmentTests(TradeBase):
    """شحنة ٦٠ × ١٠ دولار بسعر ٥٠ = ٣٠٬٠٠٠ جنيه ذمة (٦٠٠ دولار)."""

    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 20)
        shipment = self.make_shipment(quantity="60", unit_price="10", rate="50")
        self.shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def _advance(self, amount, supplier=None):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=supplier or self.supplier,
            treasury_account=self.treasury,
            payment_date=self.today,
            amount=Decimal(amount),
            user=self.admin,
            # TradeBase يقيّد رصيدًا افتتاحيًا في الدفتر بلا تهيئة
            # current_balance على حساب الخزينة، فالتحذير متوقع هنا.
            confirm_negative_treasury=True,
        )

    def test_advance_reduces_the_shipment_remaining(self):
        self.assertEqual(shipment_supplier_balance(self.shipment)["remaining_fc"], Decimal("600.00"))

        payment = self._advance("12000")
        apply_supplier_payment_to_shipment(
            self.shipment.pk, company=self.company, payment_id=payment.pk, actor=self.admin
        )

        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("360.00"))
        self.assertEqual(balance["remaining_base"], Decimal("18000.00"))
        # الدفتر: 30,000 دائن الاستلام − 12,000 مدين المقدمة.
        self.assertEqual(_balances(self.company, "2000"), Decimal("-18000.00"))

    def test_second_settlement_above_the_remaining_advance_is_refused(self):
        payment = self._advance("12000")
        apply_supplier_payment_to_shipment(
            self.shipment.pk, company=self.company, payment_id=payment.pk, actor=self.admin
        )

        # بلا الربط كان 600 دولار كاملة متبقية فيُقبل 42,000 = سداد مزدوج.
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            settle_foreign_supplier(
                self.shipment.pk,
                company=self.company,
                amount_fc=Decimal("600"),
                rate=Decimal("50"),
                payment_date=self.today,
                treasury_account=self.treasury,
                actor=self.admin,
            )

        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("360"),
            rate=Decimal("50"),
            payment_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(shipment_supplier_balance(self.shipment)["remaining_fc"], Decimal("0.00"))

    def test_same_payment_cannot_be_applied_twice(self):
        payment = self._advance("12000")
        apply_supplier_payment_to_shipment(
            self.shipment.pk, company=self.company, payment_id=payment.pk, actor=self.admin
        )
        with self.assertRaisesMessage(ValueError, "مطبَّقة على شحنة بالفعل"):
            apply_supplier_payment_to_shipment(
                self.shipment.pk, company=self.company, payment_id=payment.pk, actor=self.admin
            )

    def test_payment_of_another_supplier_is_refused(self):
        other = Supplier.objects.create(company=self.company, name="مورّد آخر")
        payment = self._advance("5000", supplier=other)
        with self.assertRaisesMessage(ValueError, "لمورّد آخر"):
            apply_supplier_payment_to_shipment(
                self.shipment.pk, company=self.company, payment_id=payment.pk, actor=self.admin
            )

    def test_advance_cannot_be_applied_to_a_shipment_not_yet_received(self):
        draft = self.make_shipment(quantity="5", unit_price="10", rate="50", status="ARRIVED")
        payment = self._advance("5000")
        with self.assertRaisesMessage(ValueError, "قبل استلام الشحنة"):
            apply_supplier_payment_to_shipment(
                draft.pk, company=self.company, payment_id=payment.pk, actor=self.admin
            )
