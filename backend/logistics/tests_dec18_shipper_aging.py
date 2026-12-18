"""أعمار مستحقات شركات الشحن في تقرير النقل (M-064 — جزء الأعمار).

الشاشة كانت تعرض إجمالي مستحق بلا أعمار، فلا يُعرف قديم الدين من حديثه،
ولا يوجد كشف لكل شركة من نفس مصدر خريطة السداد.
"""

import datetime
from decimal import Decimal

from logistics.services import logistics_reports
from logistics.tests import LogisticsBase


class ShipperAgingTests(LogisticsBase):
    def _invoice(self, pickup_date, client_price="10000", owner_price="9000"):
        wb = self.waybill(pickup_date=str(pickup_date), client_price=client_price, owner_price=owner_price)
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        # تاريخ الفاتورة هو أساس العمر: يُضبط للاختبار على تاريخ قديم.
        from retail.models import SalesInvoice

        SalesInvoice.objects.filter(pk=invoice_id).update(invoice_date=pickup_date)
        self.post_invoice(invoice_id)
        return invoice_id

    def _row(self, **kwargs):
        rows = logistics_reports(self.company, **kwargs)["shipper_receivables"]
        return next(r for r in rows if r["id"] == self.shipper.pk)

    def test_receivables_carry_age_buckets_from_the_payment_map(self):
        old_day = self.today - datetime.timedelta(days=120)
        recent_day = self.today - datetime.timedelta(days=10)
        self._invoice(old_day)
        self._invoice(recent_day)
        row = self._row()
        self.assertEqual(Decimal(row["outstanding"]), Decimal("20000"))
        self.assertEqual(Decimal(row["days_over_90"]), Decimal("10000"))
        self.assertEqual(Decimal(row["days_1_30"]), Decimal("10000"))
        self.assertEqual(Decimal(row["days_31_60"]), Decimal("0"))
        self.assertEqual(Decimal(row["current"]), Decimal("0"))

    def test_aging_as_of_follows_the_report_date(self):
        old_day = self.today - datetime.timedelta(days=45)
        self._invoice(old_day)
        row = self._row(date_to=self.today - datetime.timedelta(days=20))
        # عمر الفاتورة حتى تاريخ التقرير = 25 يومًا ⇒ شريحة 1-30 لا 31-60.
        self.assertEqual(Decimal(row["days_1_30"]), Decimal("10000"))
        self.assertEqual(Decimal(row["days_31_60"]), Decimal("0"))
        self.assertEqual(Decimal(row["days_over_90"]), Decimal("0"))

    def test_aging_date_is_reported_in_the_payload(self):
        self._invoice(self.today)
        report = logistics_reports(self.company)
        self.assertEqual(report["shipper_receivables_aging_as_of"], str(self.today))


class ProfitByPeriodBasisTests(LogisticsBase):
    """أساس الفترة = الاعتراف المحاسبي، وأساس التحميل جنبه (M-064)."""

    def test_period_rows_follow_the_journal_date_not_the_pickup_date(self):
        self.route_price(price="10000")
        pickup = self.today - datetime.timedelta(days=40)
        wb = self.waybill(pickup_date=str(pickup), client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        resp = self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": [wb["id"]]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        report = logistics_reports(self.company)
        self.assertEqual(report["profit_by_period_basis"], "recognition")
        recognized_period = self.today.strftime("%Y-%m")
        load_period = pickup.strftime("%Y-%m")
        self.assertEqual([row["period"] for row in report["profit_by_period"]], [recognized_period])
        self.assertEqual([row["period"] for row in report["profit_by_load_period"]], [load_period])
