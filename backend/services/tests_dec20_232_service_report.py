"""بند ٢٣٢ — إيراد الخدمي: فاتورة الدورة لا تُحسب مرتين في التقرير.

الفرضية: فاتورة الدورة تُربط بأوامر الشغل (`order.sales_invoice = invoice`)،
فتدخل `posted_orders` (بمبلغ الأمر) و`posted_cycles` (بقيمة الاشتراك) معًا.
لو صحت، إيراد التقرير يتضاعف؛ ولو بطلت، فالإيراد يساوي إجمالي الفاتورة.
"""

from decimal import Decimal

from services.tests import ServicesBase


class ServiceReportNoDoubleCountTests(ServicesBase):
    def test_cycle_invoice_orders_are_not_counted_twice(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        product = self.make_product(sku="PART-232")
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="999")
        self.add_material(order["id"], product, quantity="1")
        self.run_order_to_done(order["id"])

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_total = Decimal(str(resp.data["invoice_total"]))
        invoice_id = resp.data["sales_invoice"]
        self.post_sales_invoice(invoice_id)

        report = self.client.get("/api/services/reports/").data
        # الإيراد = إجمالي الفاتورة مرة واحدة (اشتراك 3000 + أمر 1079).
        self.assertEqual(Decimal(report["total_revenue"]), invoice_total)
        self.assertEqual(Decimal(report["revenue_by_contract"][0]["revenue"]), invoice_total)

        # ونفس الرقم بفلتر الفرع — التضاعف المزعوم كان «بلا فرع».
        scoped = self.client.get("/api/services/reports/", HTTP_X_BRANCH=str(self.branch.pk)).data
        self.assertEqual(Decimal(scoped["total_revenue"]), invoice_total)
