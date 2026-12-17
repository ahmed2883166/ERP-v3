"""أمر بمبلغ ثابت تحت اشتراك شهري: يُفوتر مرة واحدة عند التسليم (قرار ٤٤).

الاشتراك الشهري يغطي قيمة الاشتراك وحدها. الأمر بمبلغ ثابت متفق عليه كان
يُستثنى من الفوترة مرتين: دورة العقد لا تُدرج المبلغ (كانت تُدرج أجرة
الساعات فقط لأمر بلا مبلغ)، ومسار الفوترة المنفردة يرفض أوامر الاشتراك —
فيبقى المبلغ خارج أي فاتورة للأبد. القرار: الاعتراف بالإيراد عند تقديم
الخدمة — فاتورة مسودة لحظة الإنجاز، وعلم على الأمر يمنع التفويت مرتين.

كان في هذا الملف اختبار «billing unchanged» يثبّت السلوك القديم (الفاتورة
٣٠٨٠ والأمر billed_amount = 0) — أُعيد كتابته ليثبت الجديد.
"""

from decimal import Decimal

from services.models import ServiceOrder
from services.tests import ServicesBase


class FixedAmountUnderSubscriptionTests(ServicesBase):
    def make_monthly_contract(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        return contract

    def test_fixed_amount_is_invoiced_at_delivery_and_never_again(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")

        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))
        self.assertIsNotNone(order_obj.sales_invoice_id)
        self.assertEqual(order_obj.sales_invoice.total, Decimal("1500.00"))

        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["fixed_under_subscription"], [])

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "3000.00")
        self.assertEqual(resp.data["invoice_total"], "3000.00")
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))
