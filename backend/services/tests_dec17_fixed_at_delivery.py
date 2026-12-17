"""بند ٤٤: أمر بمبلغ ثابت تحت اشتراك شهري يُفوتر مرة واحدة عند التسليم.

الدورة تغطي قيمة الاشتراك وحدها، وأمر الاشتراك لا يُفوتر منفردًا، فمبلغه
الثابت كان يبقى خارج أي فاتورة للأبد. الاعتراف بالإيراد عند تقديم الخدمة:
فاتورة مسودة تُنشأ لحظة الإنجاز، وعلم على الأمر يمنع التفويت مرتين.
"""

from decimal import Decimal

from services.models import ServiceOrder
from services.tests import ServicesBase


class FixedAmountAtDeliveryTests(ServicesBase):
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

    def test_fixed_amount_is_invoiced_once_at_delivery(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertIsNotNone(order_obj.sales_invoice_id)
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))
        invoice_id = order_obj.sales_invoice_id
        self.assertEqual(order_obj.sales_invoice.total, Decimal("1500.00"))

        # إعادة إرسال الإنجاز لا تفوتر ثانية.
        self.client.post(f"/api/services/orders/{order['id']}/complete/", {"actual_hours": "0"}, format="json")
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.sales_invoice_id, invoice_id)

        # دورة الشهر تحمل الاشتراك وحده: الأمر مفوتر أصلًا.
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["invoice_total"], "3000.00")

    def test_order_without_fixed_amount_is_not_invoiced_at_delivery(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="100")
        self.run_order_to_done(order["id"], actual_hours="2")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order_obj.sales_invoice_id)
