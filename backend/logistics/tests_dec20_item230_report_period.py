"""بند ٢٣٠ — تقرير بأساس تحميل وحالة يوم يعيد كتابة ماضٍ.

العيب: تقرير النقل كان يوزّع إيراد الفاتورة على بوالصها بوزن سعر المستند
**الحالي**، ويقرأ حالة البوليصة والفاتورة **الآن**، فيتغيّر تقرير شهر مضى
كلما عُدّل سعر بوليصة اليوم أو تحرّكت فاتورتها اليوم.

الإصلاح: الوزن من قيد التسليم في الدفتر، والفاتورة/الحالة تُقرأ حتى نهاية
الفترة المطلوبة (date_to) لا حتى اليوم.
"""

import datetime
from decimal import Decimal

from logistics.models import Waybill
from logistics.services import logistics_reports, waybill_profit_report

from .tests import LogisticsBase


class ReportPeriodStabilityTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        # فترة ماضية: التحميل والتسليم قبل ٤٠ يومًا، والتقرير لها.
        self.past = self.today - datetime.timedelta(days=40)
        self.period_from = self.past - datetime.timedelta(days=5)
        self.period_to = self.past

    def _deliver_in_past(self, **overrides):
        # سعر صريح لا سعر مسار: بوليصة تاريخها قبل نافذة سعر المسار (٣٠ يومًا).
        payload = {"pickup_date": str(self.past), "client_price": "10000", "owner_price": "9000"}
        payload.update(overrides)
        wb = self.waybill(**payload)
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/",
            {"delivery_date": str(self.past)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return wb

    def _reports(self):
        return logistics_reports(self.company, date_from=self.period_from, date_to=self.period_to)

    def _profit_rows(self):
        report = waybill_profit_report(self.company, date_from=self.period_from, date_to=self.period_to)
        return {row["number"]: row for row in report["rows"]}, report

    def test_waybill_invoiced_after_period_still_shows_uninvoiced_in_that_period(self):
        wb = self._deliver_in_past()
        before = self._reports()
        self.assertEqual(before["uninvoiced_total"], "10000.00")
        row_before = before["uninvoiced_delivered"][0]
        self.assertEqual(row_before["status"], Waybill.Status.DELIVERED)

        # الفوترة تحصل اليوم — بعد نهاية الفترة.
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).sales_invoice_id, resp.data["id"])

        after = self._reports()
        # تقرير الفترة الماضية لم يتغيّر: البوليصة كانت مسلّمة غير مفوترة فيها.
        self.assertEqual(after["uninvoiced_total"], before["uninvoiced_total"])
        self.assertEqual(after["summary"], before["summary"])
        self.assertEqual(after["uninvoiced_delivered"][0]["status"], Waybill.Status.DELIVERED)

    def test_price_edited_after_period_does_not_move_the_distribution(self):
        first = self._deliver_in_past()
        second = self._deliver_in_past(owner=self.owner2.pk, vehicle=None, driver=None)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [first["id"], second["id"]], "invoice_date": str(self.past)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])

        rows_before, report_before = self._profit_rows()
        first_number = Waybill.objects.get(pk=first["id"]).number
        second_number = Waybill.objects.get(pk=second["id"]).number
        self.assertEqual(rows_before[first_number]["ledger_revenue"], "10000.00")
        self.assertEqual(rows_before[second_number]["ledger_revenue"], "10000.00")
        # الوزن من الدفتر لكل الصفوف (لا سعر مستند).
        self.assertEqual(report_before["weight_basis"]["document"], 0)

        # تعديل سعر المستند اليوم (تصحيح مستند لاحق): الوزن الدفتري لا يتغيّر.
        Waybill.objects.filter(pk=second["id"]).update(client_price=Decimal("20000"))

        rows_after, _report_after = self._profit_rows()
        self.assertEqual(rows_after[first_number]["ledger_revenue"], "10000.00")
        self.assertEqual(rows_after[second_number]["ledger_revenue"], "10000.00")
        self.assertEqual(rows_after[second_number]["ledger_revenue"], rows_before[second_number]["ledger_revenue"])

    def test_cancelled_waybill_consumes_no_distribution_weight(self):
        first = self._deliver_in_past()
        second = self._deliver_in_past(owner=self.owner2.pk, vehicle=None, driver=None)
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [first["id"], second["id"]], "invoice_date": str(self.past)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        first_number = Waybill.objects.get(pk=first["id"]).number
        second_number = Waybill.objects.get(pk=second["id"]).number
        rows, _report = self._profit_rows()
        self.assertEqual(rows[first_number]["ledger_revenue"], "10000.00")
        self.assertEqual(rows[second_number]["ledger_revenue"], "10000.00")

        # إلغاء بوليصة مفوترة غير متاح من الواجهة؛ الحالة تُفرض مباشرة لتثبيت
        # أن الملغاة لا تستهلك وزن توزيع: نصيبها يرجع لبقية بوالص الفاتورة.
        Waybill.objects.filter(pk=second["id"]).update(status=Waybill.Status.CANCELLED)
        rows_after, _report_after = self._profit_rows()
        self.assertEqual(rows_after[first_number]["ledger_revenue"], "20000.00")
        self.assertEqual(Decimal(rows_after[second_number]["ledger_revenue"]), Decimal("0"))
        total = sum(Decimal(row["ledger_revenue"]) for row in rows_after.values())
        self.assertEqual(total, Decimal("20000.00"))
