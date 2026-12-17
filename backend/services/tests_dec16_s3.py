"""بنود القسم ٣ من مراجعة ١٦ ديسمبر — الخدمات (٣/١، ٣/٤، ٣/٦).

كل اختبار يعيد سيناريو التقرير نفسه على الكود الحالي.
"""

import datetime

from partners.models import Customer
from services.models import ServiceBillingCycle, ServiceWorkOrderMaterial
from services.tests import ServicesBase


class CycleInvoiceDraftFrozenTests(ServicesBase):
    """٣/١: فاتورة دورة اشتراك مسودة كانت تُعدَّل (عميل/بنود) فتخالف الدورة 3,100."""

    def setUp(self):
        super().setUp()
        self.contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(self.contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{self.contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cycle = ServiceBillingCycle.objects.get(pk=resp.data["id"])
        self.invoice = self.cycle.sales_invoice
        self.assertIsNotNone(self.invoice)

    def test_customer_of_cycle_invoice_is_frozen(self):
        other = Customer.objects.create(company=self.company, name="عميل آخر")
        resp = self.client.patch(f"/api/retail/invoices/{self.invoice.pk}/", {"customer": other.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.customer_id, self.cycle.contract.customer_id)

    def test_lines_of_cycle_invoice_are_frozen(self):
        line = self.invoice.lines.first()
        resp = self.client.patch(
            f"/api/retail/invoices/{self.invoice.pk}/",
            {"lines": [{"product": line.product_id, "quantity": "1", "unit_price": "1"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.total, self.cycle.amount)


class FutureCycleTests(ServicesBase):
    """٣/٤: توليد دورة لفترة مستقبلية (بعد ٦ أشهر) كان يمر بفاتورة مسودة مؤرخة مستقبلًا."""

    def setUp(self):
        super().setUp()
        self.contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(self.contract["id"])

    def test_future_period_cycle_refused(self):
        future = self.today + datetime.timedelta(days=180)
        resp = self.client.post(
            f"/api/services/contracts/{self.contract['id']}/generate-cycle/",
            {"period": str(future)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(ServiceBillingCycle.objects.filter(contract_id=self.contract["id"]).count(), 0)

    def test_future_invoice_date_refused(self):
        future = self.today + datetime.timedelta(days=30)
        resp = self.client.post(
            f"/api/services/contracts/{self.contract['id']}/generate-cycle/",
            {"period": str(self.today), "invoice_date": str(future)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(ServiceBillingCycle.objects.filter(contract_id=self.contract["id"]).count(), 0)

    def test_future_as_of_refused(self):
        future = self.today + datetime.timedelta(days=400)
        resp = self.client.post("/api/services/contracts/generate-due-invoices/", {"as_of": str(future)}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(ServiceBillingCycle.objects.count(), 0)


class UnconsumedMaterialGuardTests(ServicesBase):
    """٣/٦ (بند ٤٠): التقرير قال إن أمرًا بخامة غير مصروفة يُفوتر وتُستبعد الخامة بصمت.

    الحقيقة: `_material_invoice_lines` يرفض أي خامة غير مصروفة، والمسارين
    (فاتورة من أوامر، ودورة الاشتراك) بينادوا عليه. الاختبار يثبت الحارس على
    حالة لا يصلها الـAPI: إتمام الأمر يصرف الخامات تلقائيًا، وإضافة خامة
    لأمر منفذ مرفوضة — فالحالة تُصنع هنا مباشرة في القاعدة (بيانات قديمة/مستوردة).
    """

    def test_cycle_refuses_order_with_unconsumed_material(self):
        contract = self.make_contract(
            title="اشتراك صيانة شهري",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
            billing_day=1,
        )
        self.activate_contract(contract["id"])
        product = self.make_product(sku="PART-LEGACY", sale="500")
        # أمر بلا مبلغ ثابت (أجرة ساعات): لا يُفوتر عند التسليم، فيبقى DONE
        # ويصل لدورة العقد — وهي الحالة التي يحرسها هذا الاختبار. الأمر
        # بمبلغ ثابت يُفوتر عند التسليم (قرار ٤٤) فلا يصل للدورة أصلًا.
        order = self.make_order(contract=contract["id"], customer=None, branch=None, amount="0", hourly_rate="100")
        material = self.add_material(order["id"], product, quantity="1")
        self.run_order_to_done(order["id"])
        ServiceWorkOrderMaterial.objects.filter(pk=material["id"]).update(consumed=False)

        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لم تُصرف", str(resp.data))
        self.assertEqual(ServiceBillingCycle.objects.filter(contract_id=contract["id"]).count(), 0)
