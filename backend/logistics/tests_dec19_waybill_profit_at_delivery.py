"""ربح البوليصة يُعترف به عند التسليم: تقرير الربح يقرأ إيراد الاستحقاق.

قرار ١٩ ديسمبر ٢٠٢٦: الإيراد يُعترف به عند التسليم لا عند الفاتورة، فبوليصة
مسلَّمة ولم تُفوتر إيرادها في قيد الاستحقاق (4010/1230). تقرير الربح كان
يقرأ قيد الفاتورة وحده، فيعطيها إيرادًا صفرًا وتكلفة كاملة وربحًا سالبًا
حتى تُفوتر. الآن يقرأ الاستحقاق الصافي: قيد التسليم ناقص عكسه عند الفوترة،
فلا يضيع الربح قبل الفاتورة ولا يتكرر بعدها.
"""

from decimal import Decimal

from .services import waybill_profit_report
from .tests import LogisticsBase


class WaybillProfitAtDeliveryTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price(price="10000")

    def invoice(self, waybill_id, day):
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [waybill_id], "invoice_date": str(day)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_invoice(resp.data["id"])
        return resp.data

    def row(self, waybill_id):
        report = waybill_profit_report(self.company)
        return next(row for row in report["rows"] if row["id"] == waybill_id), report

    def test_delivered_uninvoiced_waybill_shows_its_profit_from_delivery(self):
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])

        row, report = self.row(wb["id"])
        # الإيراد معترف به في الدفتر (4010) والتكلفة كذلك (6100)، والربح 1,000
        # من لحظة التسليم — لا صفر إيراد وتكلفة كاملة كما كان قبل الإصلاح.
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))
        self.assertEqual(Decimal(row["unbilled_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["ledger_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["ledger_cost"]), Decimal("9000.00"))
        self.assertEqual(Decimal(row["ledger_profit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_profit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["totals"]["unbilled_revenue"]), Decimal("10000.00"))

    def test_invoicing_keeps_one_revenue_and_one_profit(self):
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        self.invoice(wb["id"], self.today)

        row, report = self.row(wb["id"])
        # بعد الفاتورة: الاستحقاق انعكس فصار صفرًا، والإيراد من الفاتورة وحده.
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(Decimal(row["unbilled_revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["ledger_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(row["ledger_profit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_revenue"]), Decimal("10000.00"))
        self.assertEqual(Decimal(report["totals"]["ledger_profit"]), Decimal("1000.00"))

    def test_document_profit_stays_a_comparison_only(self):
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        row, report = self.row(wb["id"])
        self.assertEqual(Decimal(row["document_profit"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["difference"]), Decimal("0.00"))
        self.assertEqual(report["basis"], "ledger")
