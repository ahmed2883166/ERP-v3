"""SVC-2: الإنهاء يتجاهل الدورات المستقبلية المولّدة والأوامر المفتوحة/المنفذة.

قبل الإصلاح: `terminate_contract` كان ينهي العقد ويسوّي شهر الإنهاء فقط،
فدورة الشهر التالي تبقى «مولّدة» وتُفوتر على عميل أنهى الخدمة، وأمر شغل
مفتوح أو منفذ غير مفوتر يبقى بلا مسار على عقد منتهٍ.
"""

import datetime

from retail.models import SalesInvoice
from services.models import ServiceBillingCycle, ServiceContract

from .tests import ServicesBase


class TerminateFutureCycleTests(ServicesBase):
    def _contract_with_current_cycle(self):
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_sales_invoice(resp.data["sales_invoice"])
        return ServiceContract.objects.get(pk=contract["id"])

    def _next_month(self):
        return (self.today.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)

    def _generate_next_cycle(self, contract):
        """دورة الشهر التالي كما توجد فعلًا في الإنتاج.

        الواجهة ترفض توليد دورة لفترة مستقبلية، لكن الدورة تُولَّد أول
        الشهر ثم يُنهى العقد بتاريخ رجعي، فتبقى دورة «مستقبلية» قائمة.
        """
        start = self._next_month()
        return ServiceBillingCycle.objects.create(
            company=contract.company,
            branch=contract.branch,
            contract=contract,
            period_start=start,
            period_end=(start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1),
            invoice_date=start,
            amount=contract.price,
            status=ServiceBillingCycle.Status.GENERATED,
        )

    def _terminate(self, contract, date=None):
        return self.client.post(
            f"/api/services/contracts/{contract.pk}/terminate/",
            {"termination_date": str(date or self.today), "reason": "طلب العميل"},
            format="json",
        )

    def test_future_generated_cycle_is_cancelled_on_termination(self):
        contract = self._contract_with_current_cycle()
        self._generate_next_cycle(contract)
        resp = self._terminate(contract)
        self.assertEqual(resp.status_code, 200, resp.content)
        future = ServiceBillingCycle.objects.get(contract=contract, period_start=self._next_month())
        self.assertEqual(future.status, ServiceBillingCycle.Status.CANCELLED)

    def test_termination_refused_while_an_order_is_open(self):
        contract = self._contract_with_current_cycle()
        self.make_order(contract=contract.pk, title="زيارة مفتوحة")
        resp = self._terminate(contract)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أوامر شغل مفتوحة", str(resp.data))

    def test_termination_refused_while_an_executed_order_is_unbilled(self):
        contract = self._contract_with_current_cycle()
        order = self.make_order(contract=contract.pk, title="زيارة منفذة")
        self.run_order_to_done(order["id"])
        resp = self._terminate(contract)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير مفوترة", str(resp.data))

    def test_termination_refused_when_a_future_cycle_has_an_invoice(self):
        contract = self._contract_with_current_cycle()
        future = self._generate_next_cycle(contract)
        # فاتورة مسودة كافية: أي فاتورة على دورة بعد الإنهاء تمنع الإنهاء
        # الصامت — تُعكس أو تُشعر دائنًا أولًا.
        invoice = SalesInvoice.objects.create(
            company=contract.company,
            branch=contract.branch,
            customer=contract.customer,
            invoice_date=future.period_start,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.admin,
        )
        future.sales_invoice = invoice
        future.save(update_fields=["sales_invoice"])
        resp = self._terminate(contract)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بعد تاريخ الإنهاء", str(resp.data))
