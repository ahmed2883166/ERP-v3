"""أمر بمبلغ ثابت تحت اشتراك شهري: يُفوتر مرة واحدة مع أول دورة (SV-02).

الاشتراك الشهري يغطي قيمة الاشتراك وحدها. الأمر بمبلغ ثابت متفق عليه كان
يُستثنى من الفوترة مرتين: دورة العقد لا تُدرج المبلغ (كانت تُدرج أجرة
الساعات فقط لأمر بلا مبلغ)، ومسار الفوترة المنفردة يرفض أوامر الاشتراك —
فيبقى المبلغ خارج أي فاتورة للأبد. القرار: يُفوتر مرة واحدة مع أول دورة
عقد تُولَّد له، ويُوسم الأمر مفوترًا فلا يتكرر في دورة تالية.
"""

import datetime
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

    def test_fixed_amount_is_invoiced_once_with_the_cycle(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")

        # قبل توليد الدورة: المبلغ معلّق ومُعلن، لا يضيع صامتًا.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["fixed_under_subscription"]), 1, resp.data)
        self.assertEqual(resp.data["fixed_under_subscription_total"], "1500.00")
        # والتقرير يعرض المبلغ المستحق كاملًا (اشتراك الأمر الثابت + الخامات).
        unbilled = {row["id"]: row for row in resp.data["unbilled_done"]}
        self.assertEqual(unbilled[order["id"]]["estimated_amount"], "1500.00")

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "3000.00")
        # الفاتورة = الاشتراك 3000 + المبلغ الثابت 1500 مرة واحدة.
        self.assertEqual(resp.data["invoice_total"], "4500.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))
        self.assertIsNotNone(order_obj.sales_invoice_id)

        # بعد الفوترة يخرج من قائمة المعلّق.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.data["fixed_under_subscription"], [])

        # الدورة التالية لا تحمل المبلغ مرة ثانية: الأمر مفوتر أصلًا.
        next_month = self.today.replace(day=1) + datetime.timedelta(days=32)
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(next_month)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["invoice_total"], "3000.00")
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.billed_amount, Decimal("1500.00"))

    def test_hourly_order_under_subscription_still_billed_without_double_count(self):
        contract = self.make_monthly_contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="100")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # الاشتراك 3000 + ساعتان × 100.
        self.assertEqual(resp.data["invoice_total"], "3200.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.billed_amount, Decimal("200.00"))
