"""أمر بمبلغ ثابت تحت اشتراك شهري: يظهر في التقرير ولا تتغير الفوترة (SV-02).

دورة العقد تغطي الخدمة بالاشتراك، والأمر لا يُفوتر منفردًا — فمبلغه
الثابت يبقى خارج أي فاتورة. هل يُفوتر فوق الاشتراك؟ قرار محاسبي مفتوح،
فالتقرير يعرض المبلغ المعلّق بوضوح ولا يغيّر التوليد.
"""

import datetime

from services.models import ServiceOrder
from services.tests import ServicesBase


class FixedAmountUnderSubscriptionReportTests(ServicesBase):
    def test_fixed_amount_under_subscription_is_reported_and_billing_unchanged(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        # أمر بمبلغ ثابت 1500 تحت الاشتراك — لا يدخل أي فاتورة.
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="1500", hourly_rate="0")
        self.run_order_to_done(order["id"], actual_hours="0")

        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["fixed_under_subscription"]
        self.assertEqual(len(rows), 1, resp.data)
        row = rows[0]
        self.assertEqual(row["id"], order["id"])
        self.assertEqual(row["amount"], "1500.00")
        self.assertEqual(row["contract"], contract["id"])
        self.assertEqual(row["contract_title"], "اشتراك صيانة شهري")
        self.assertEqual(row["period"], self.today.strftime("%Y-%m"))
        self.assertEqual(
            row["period_start"],
            str(datetime.date(self.today.year, self.today.month, 1)),
        )
        self.assertEqual(resp.data["fixed_under_subscription_total"], "1500.00")
        self.assertIn("اشتراك شهري", resp.data["fixed_under_subscription_label"])

        # الفوترة نفسها لم تتغير: الدورة تغطي الخدمة بالاشتراك وحده.
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "3000.00")
        self.assertEqual(resp.data["invoice_total"], "3000.00")
        order_obj = ServiceOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, ServiceOrder.Status.INVOICED)
        self.assertEqual(order_obj.billed_amount, 0)

        # بعد دخوله الدورة يخرج من قائمة المبالغ المعلّقة.
        resp = self.client.get("/api/services/reports/")
        self.assertEqual(resp.data["fixed_under_subscription"], [])
        self.assertEqual(resp.data["fixed_under_subscription_total"], "0.00")
