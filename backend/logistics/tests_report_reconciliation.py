"""تقرير النقل يطابق الدفاتر: مرتجعات وبنود مرنة وفي الطريق ومعكوسة."""

from decimal import Decimal

from accounting.services import get_account
from retail.models import SalesInvoice, SalesReturn, SalesReturnLine
from retail.services import post_sales_return, reverse_sales_invoice

from .models import TransportInvoiceAdjustmentItem, Waybill
from .tests import LogisticsBase


class LogisticsReportReconciliationTests(LogisticsBase):
    def test_report_matches_books_six_waybills(self):
        self.route_price(price="10000")
        item = TransportInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.shipper,
            name="رسوم",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("0"),
        )
        waybills = [self.waybill() for _ in range(6)]
        for wb in waybills[:5]:
            self.deliver(wb["id"])
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{waybills[5]['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)

        # أربع بوالص مفوترة معًا: 40,000 + إضافة 500.
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"] for wb in waybills[:4]], "adjustments": [{"item": item.pk}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.post_invoice(invoice.pk)

        # مرتجعان مرحّلان 10,300 × 2 = 20,600 قبل الضريبة.
        for number in ("SR-T1", "SR-T2"):
            ret = SalesReturn.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.shipper,
                sales_invoice=invoice,
                number=number,
                return_date=self.today,
            )
            SalesReturnLine.objects.create(
                sales_return=ret,
                product=invoice.lines.get().product,
                quantity=Decimal("1"),
                unit_price=Decimal("10300"),
                tax_rate=Decimal("0"),
            )
            post_sales_return(ret, created_by=self.admin)

        # بوليصة مسوّاة مع صاحبها ثم عُكست فاتورتها ولم تُحرَّر.
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [waybills[4]["id"]], "adjustments": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        reversed_invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.post_invoice(reversed_invoice.pk)
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [waybills[4]["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        reversed_invoice.refresh_from_db()
        reverse_sales_invoice(reversed_invoice, created_by=self.admin)
        self.assertEqual(Waybill.objects.get(pk=waybills[4]["id"]).status, Waybill.Status.SETTLED)

        # الدفاتر: إيراد 40,000 − مرتجعات 20,600 + إضافة 500 = 19,900،
        # والتكلفة كلها 45,000 مثبتة عند التسليم (لا تأجيل في 1220)،
        # والفاتورة المعكوسة ترجع إيرادها مستحقًا غير مفوتر في 4010/1230.
        self.assertEqual(-self.gl("4000") - self.gl("4200"), Decimal("19900.00"))
        self.assertEqual(self.gl("6100"), Decimal("45000.00"))
        self.assertEqual(self.gl("1220"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))
        self.assertEqual(self.gl("1230"), Decimal("10000.00"))

        resp = self.client.get("/api/logistics/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        summary = resp.data["summary"]
        self.assertEqual(summary["client_total"], "19900.00")
        self.assertEqual(summary["adjustments_total"], "500.00")
        self.assertEqual(summary["returns_total"], "20600.00")
        self.assertEqual(summary["owner_gross"], "36000.00")
        self.assertEqual(summary["profit"], "-16100.00")
        self.assertEqual(summary["in_transit_client_total"], "10000.00")
        self.assertEqual(summary["in_transit_profit"], "1000.00")
        self.assertEqual(summary["uninvoiced_client_total"], "10000.00")
        self.assertEqual(summary["deferred_cost"], "9000.00")  # نفس رقم ما قبل التغيير: تكلفة غير مفوترة

        by_shipper = resp.data["by_shipper"][0]
        self.assertEqual(by_shipper["waybills"], 6)
        self.assertEqual(by_shipper["client_total"], "19900.00")
        self.assertEqual(by_shipper["profit"], "-16100.00")

        by_status = {row["status"]: row for row in resp.data["by_status"]}
        self.assertEqual(by_status["INVOICED"]["waybills"], 4)
        self.assertEqual(by_status["INVOICED"]["client_total"], "19900.00")
        self.assertEqual(by_status["IN_TRANSIT"]["client_total"], "0.00")
        self.assertEqual(by_status["IN_TRANSIT"]["profit"], "0.00")
        self.assertEqual(by_status["IN_TRANSIT"]["in_transit_client_total"], "10000.00")
        self.assertNotIn("SETTLED", by_status)
        self.assertEqual(by_status["DELIVERED"]["waybills"], 1)
        self.assertEqual(by_status["DELIVERED"]["client_total"], "0.00")
        self.assertEqual(by_status["DELIVERED"]["uninvoiced_client_total"], "10000.00")
        self.assertEqual(by_status["DELIVERED"]["deferred_cost"], "9000.00")

        self.assertEqual(len(resp.data["uninvoiced_delivered"]), 1)
        uninvoiced = resp.data["uninvoiced_delivered"][0]
        self.assertEqual(uninvoiced["id"], waybills[4]["id"])
        self.assertEqual(uninvoiced["status"], "DELIVERED")
        self.assertEqual(uninvoiced["deferred_cost"], "9000.00")
        self.assertEqual(resp.data["uninvoiced_total"], "10000.00")
        self.assertEqual(resp.data["uninvoiced_deferred_cost_total"], "9000.00")

        receivables = resp.data["shipper_receivables"][0]
        self.assertEqual(receivables["invoiced"], "19900.00")
        self.assertEqual(receivables["returns"], "20600.00")
        self.assertEqual(receivables["outstanding"], "19900.00")
