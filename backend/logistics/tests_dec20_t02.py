"""T-02 (متوسط): تسلسل تواريخ النقل.

لا تسوية قبل التسليم، ولا فاتورة قبل التسليم، ولا تسليم قبل التحميل —
كلها كانت تمر فتقلب أرصدة سنة سابقة أو تثبت إيرادًا قبل الخدمة.
"""

import datetime

from .models import Waybill
from .services import create_invoice_from_waybills, create_owner_settlement, transition_waybill

from .tests import LogisticsBase


class DateOrderTests(LogisticsBase):
    def _delivered_waybill(self, delivery=None):
        self.route_price()
        wb = self.waybill()
        transition_waybill(wb["id"], Waybill.Status.CONFIRMED, company=self.company, actor=self.admin)
        transition_waybill(wb["id"], Waybill.Status.IN_TRANSIT, company=self.company, actor=self.admin)
        transition_waybill(
            wb["id"],
            Waybill.Status.DELIVERED,
            company=self.company,
            actor=self.admin,
            delivery_date=delivery or self.today,
            treasury_account=self.treasury,
        )
        return Waybill.objects.get(pk=wb["id"])

    def test_delivery_before_pickup_is_refused(self):
        self.route_price()
        wb = self.waybill()
        transition_waybill(wb["id"], Waybill.Status.CONFIRMED, company=self.company, actor=self.admin)
        transition_waybill(wb["id"], Waybill.Status.IN_TRANSIT, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ التحميل"):
            transition_waybill(
                wb["id"],
                Waybill.Status.DELIVERED,
                company=self.company,
                actor=self.admin,
                delivery_date=self.today - datetime.timedelta(days=2),
                treasury_account=self.treasury,
            )

    def test_settlement_before_delivery_is_refused(self):
        waybill = self._delivered_waybill()
        with self.assertRaisesMessage(ValueError, "يسبق تسليم البوليصة"):
            create_owner_settlement(
                company=self.company,
                branch=self.branch,
                owner=waybill.owner,
                waybill_ids=[waybill.pk],
                treasury_account=self.treasury,
                settlement_date=self.today - datetime.timedelta(days=3),
                actor=self.admin,
            )

    def test_invoice_before_delivery_is_refused(self):
        waybill = self._delivered_waybill()
        with self.assertRaisesMessage(ValueError, "يسبق تسليم البوليصة"):
            create_invoice_from_waybills(
                company=self.company,
                waybill_ids=[waybill.pk],
                invoice_date=self.today - datetime.timedelta(days=3),
                actor=self.admin,
            )

    def test_invoice_on_delivery_date_is_accepted(self):
        waybill = self._delivered_waybill()
        invoice = create_invoice_from_waybills(
            company=self.company, waybill_ids=[waybill.pk], invoice_date=waybill.delivery_date, actor=self.admin
        )
        self.assertIsNotNone(invoice.pk)
        self.assertEqual(invoice.invoice_date, waybill.delivery_date)
