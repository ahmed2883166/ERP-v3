"""دفعة ١٤ ديسمبر — الخدمات: دورة اشتراك واحدة للشهر، أجرة الساعات في تقرير
غير المفوتر، ومنع نقل خامة إلى أمر مغلق.
"""

from decimal import Decimal

from services.models import ServiceBillingCycle
from services.services import generate_billing_cycle, service_reports
from services.tests import ServicesBase


class BillingCyclePerMonthTests(ServicesBase):
    def test_editing_contract_dates_does_not_duplicate_month_cycle(self):
        # «النهاردة» تُثبت على يوم ٢٠: في أول الشهر يصبح تاريخ التعديل
        # (day=min(15, today.day)) هو نفسه تاريخ البدء فلا يتغيّر شيء ويقبل
        # الحفظ، والتست يقيس رفض التعديل لا قبول لا-تغيير.
        self.today = self.today.replace(day=20)
        contract = self.make_contract(
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        first, created = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        self.assertTrue(created)

        # بعد وجود دورة مولّدة صار للعقد أساس مرحّل، فتعديل تاريخ البدء
        # (أو العميل/الفرع/العملة) يُرفض صراحة: الدورة المولّدة بُنيت على
        # الأساس القديم، وتعديله يجعل التالية تُفوتر بأساس آخر بلا أثر في
        # السابقة. الرفض هو السلوك الصحيح، لا خطأ في الحفظ.
        resp = self.client.patch(
            f"/api/services/contracts/{contract['id']}/",
            {"start_date": str(self.today.replace(day=min(15, self.today.day)))},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("دورة فوترة مولّدة", str(resp.data))
        # ولا دورة ثانية: الشهر نفسه ما زال يُفوتر مرة واحدة.
        second, created_again = generate_billing_cycle(contract["id"], period_day=self.today, actor=self.admin)
        self.assertFalse(created_again)
        self.assertEqual(second.pk, first.pk)
        self.assertEqual(
            ServiceBillingCycle.objects.filter(contract_id=contract["id"])
            .exclude(status=ServiceBillingCycle.Status.CANCELLED)
            .count(),
            1,
        )

    def test_editing_contract_dates_before_any_cycle_is_allowed(self):
        """الحدّ الآخر: عقد بلا دورة مولّدة — تعديل تاريخ البدء يعدّي.

        الحارس يقف عند وجود أساس مرحّل فقط؛ عقد لم تُولَّد له دورة يبقى
        قابلًا للتعديل، وإلا مُنع تصحيح عقد أُنشئ بالغلط.
        """
        contract = self.make_contract(
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        self.assertFalse(ServiceBillingCycle.objects.filter(contract_id=contract["id"]).exists())
        resp = self.client.patch(
            f"/api/services/contracts/{contract['id']}/",
            {"start_date": str(self.today.replace(day=min(15, self.today.day)))},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class UnbilledHourlyChargeTests(ServicesBase):
    def test_unbilled_report_includes_hours_for_subscription_order_without_fixed_amount(self):
        contract = self.make_contract(
            billing_mode="MONTHLY",
            price="2000",
            hourly_rate="100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        order = self.make_order(contract=contract["id"], amount="0")
        self.run_order_to_done(order["id"], actual_hours="2")

        report = service_reports(company=self.company)
        rows = {row["id"]: row for row in report["unbilled_done"]}
        self.assertIn(order["id"], rows)
        # أجرة الساعات (2 × 100) تُفوتر في دورة الاشتراك، فيجب أن تظهر هنا.
        self.assertEqual(Decimal(rows[order["id"]]["estimated_amount"]), Decimal("200.00"))


class MaterialMoveToClosedOrderTests(ServicesBase):
    def test_material_cannot_move_to_invoiced_order(self):
        product = self.make_product(sku="MOVE-1")
        draft = self.make_order(title="أمر مفتوح")
        material = self.add_material(draft["id"], product, quantity="1")

        closed = self.make_order(title="أمر منفذ")
        self.run_order_to_done(closed["id"])

        resp = self.client.patch(f"/api/services/materials/{material['id']}/", {"order": closed["id"]}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        from services.models import ServiceWorkOrderMaterial

        self.assertEqual(
            ServiceWorkOrderMaterial.objects.get(pk=material["id"]).order_id,
            draft["id"],
        )
