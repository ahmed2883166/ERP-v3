"""أمر بمبلغ ثابت تحت اشتراك شهري: قرار ٣/١٠ — يُفوتر مرة واحدة.

الأمر يُفوتر بقيمته مع أول دورة تالية (والدورة تستدرك أمرًا اكتمل بعد
توليد دورة شهره)، أو كمستند منفرد عبر create-invoice. الأمر يصبح INVOICED
في الحالتين فيخرج من الدورة التالية، فلا فوترة مزدوجة ولا أمر يضيع.
"""

import datetime

from django.utils import timezone

from services.models import ServiceOrder
from services.tests import ServicesBase


class FixedAmountUnderSubscriptionTests(ServicesBase):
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

    def test_fixed_amount_is_invoiced_once_with_the_cycle(self):
        contract = self._contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")

        # قبل الدورة: ظاهر كمستحق لم تُصدر فاتورته.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(len(resp.data["fixed_under_subscription"]), 1, resp.data)
        self.assertEqual(resp.data["fixed_under_subscription_total"], "1500.00")

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # قيمة الاشتراك 3,000 + الأمر الثابت 1,500 — فوترة واحدة.
        self.assertEqual(resp.data["amount"], "3000.00")
        self.assertEqual(resp.data["invoice_total"], "4500.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 1500)

        # بعد الفوترة يخرج من قائمة المعلّق، ولا دورة ثانية تكرر الفوترة.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.data["fixed_under_subscription"], [])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["invoice_total"], "4500.00")

    def test_fixed_amount_can_be_invoiced_standalone(self):
        contract = self._contract()
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total"], "1500.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)

        # الدورة بعده لا تعيد فوترته.
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["invoice_total"], "3000.00")

    def test_order_that_missed_its_month_cycle_is_caught_up_by_the_next_one(self):
        last_month_day = self.today.replace(day=1) - datetime.timedelta(days=1)
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(last_month_day.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        # دورة الشهر الماضي وُلّدت قبل وجود الأمر.
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(last_month_day)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["invoice_total"], "3000.00")

        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")
        # الأمر اكتمل بعد توليد دورة شهره: تاريخ اكتماله في الشهر الماضي.
        ServiceOrder.objects.filter(pk=order["id"]).update(completed_at=timezone.now() - datetime.timedelta(days=40))

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # دورة الشهر الحالي تستدركه: 3,000 اشتراك + 1,500 الأمر.
        self.assertEqual(resp.data["invoice_total"], "4500.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 1500)
