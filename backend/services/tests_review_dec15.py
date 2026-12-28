"""مراجعة 15/12/2026 — الدفعة 12 (الخدمات):

C5  إلغاء عقد اشتراك له أمر منفّذ غير مفوتر كان يمرّ، فيبقى الأمر «منفذ»
    بلا مسار فوترة (الدورة لا تُولَّد لعقد ملغى) — يُعلَّق للأبد.
C11 تعديل العميل/الفرع/السعر/تاريخ النهاية بعد وجود دورة فوترة.
"""

import datetime
from decimal import Decimal


from partners.models import Customer
from services.models import ServiceContract, ServiceOrder
from services.tests import ServicesBase


class CancelContractWithDoneOrderTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.contract = self.make_contract(billing_mode="MONTHLY", price="1000")
        self.activate_contract(self.contract["id"])
        self.order = self.make_order(contract=self.contract["id"], amount="500")
        self.run_order_to_done(self.order["id"])

    def test_cancel_refuses_when_done_order_is_unbilled(self):
        resp = self.client.post(f"/api/services/contracts/{self.contract['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        contract = ServiceContract.objects.get(pk=self.contract["id"])
        self.assertEqual(contract.status, ServiceContract.Status.ACTIVE)
        order = ServiceOrder.objects.get(pk=self.order["id"])
        self.assertEqual(order.status, ServiceOrder.Status.DONE)


class ContractEditAfterBillingTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.contract = self.make_contract(
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
            end_date=str(self.today.replace(day=28)),
        )
        self.activate_contract(self.contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{self.contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.other_customer = Customer.objects.create(company=self.company, name="عميل آخر")

    def test_customer_frozen_after_cycle_exists(self):
        resp = self.client.patch(
            f"/api/services/contracts/{self.contract['id']}/",
            {"customer": self.other_customer.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        contract = ServiceContract.objects.get(pk=self.contract["id"])
        self.assertEqual(contract.customer_id, self.customer.pk)

    def test_end_date_cannot_move_before_generated_period(self):
        # نهاية قبل نهاية الدورة المولّدة لكن بعد بداية العقد: يمرّ فحص
        # الترتيب القديم ويترك الفترة المولّدة بلا غطاء.
        # التاريخ صريح لا «اليوم − ١»: كان بيساوي نهاية العقد نفسها يوم ٢٩،
        # فيبقى التعديل بلا تغيير ويعدّي ٢٠٠ بدل ٤٠٠ (تست بيتغيّر حسب يوم
        # الشهر). النهاية الحالية للعقد = اليوم.replace(day=28)، والدورة
        # المولّدة على اليوم — فالتاريخ اللي قبلها بيوم واحد هو ٢٧ دايمًا.
        resp = self.client.patch(
            f"/api/services/contracts/{self.contract['id']}/",
            {"end_date": str(self.today.replace(day=27))},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_price_change_with_unposted_cycle_is_rejected(self):
        resp = self.client.patch(
            f"/api/services/contracts/{self.contract['id']}/",
            {"price": "2000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        contract = ServiceContract.objects.get(pk=self.contract["id"])
        self.assertEqual(contract.price, Decimal("1000"))

    def test_title_and_notes_still_editable(self):
        resp = self.client.patch(
            f"/api/services/contracts/{self.contract['id']}/",
            {"title": "عقد صيانة معدّل", "notes": "ملاحظة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
