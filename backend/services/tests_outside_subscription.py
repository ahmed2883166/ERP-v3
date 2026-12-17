"""أمر شغل خارج نطاق الاشتراك: التزام أداء منفصل يُفوتر بقيمته.

القرار (مراجعة ١٦/١٢، بند ٤٤): خانة «خارج نطاق الاشتراك» مغلقة افتراضيًا
فيغطي الاشتراك الأمر ولا فوترة مزدوجة؛ ولو فُتحت فالخدمة خارج نطاق العقد
فتُفوتر بقيمتها مع دورة العقد (IFRS 15 — مقابل منفصل مقابل خدمة منفصلة).
"""

from decimal import Decimal

from services.models import ServiceOrder
from services.tests import ServicesBase


class OutsideSubscriptionOrderTests(ServicesBase):
    def _contract(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        return contract

    def test_flagged_order_is_invoiced_on_top_of_the_subscription(self):
        contract = self._contract()
        order = self.make_order(
            contract=contract["id"],
            customer=None,
            branch=None,
            amount="1500",
            hourly_rate="0",
            bill_outside_subscription=True,
        )
        self.run_order_to_done(order["id"], actual_hours="0")
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # قيمة الاشتراك 3,000 + أمر خارج النطاق 1,500.
        self.assertEqual(resp.data["amount"], "3000.00")
        self.assertEqual(resp.data["invoice_total"], "4500.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))
        # وخرج من قائمة المبالغ المغطاة لأن مصدره صار فاتورة.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.data["fixed_under_subscription"], [])

    def test_flagged_order_can_be_invoiced_on_its_own(self):
        contract = self._contract()
        order = self.make_order(
            contract=contract["id"],
            customer=None,
            branch=None,
            amount="1500",
            hourly_rate="0",
            bill_outside_subscription=True,
        )
        self.run_order_to_done(order["id"], actual_hours="0")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total"], "1500.00")
