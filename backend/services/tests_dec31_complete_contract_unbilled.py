"""إكمال عقد فيه أمر شغل «منفذ» بلا فاتورة — كان يمرّ ويضيّع إيراده.

`cancel_contract` و`terminate_contract` كان لهما حارس صريح على أمر منفذ
غير مفوتر، و`complete_contract` سايبه. الأثر: الأمر لا يُفوتر منفردًا بعد
الإكمال (الفوترة المنفردة ترفض أمرًا مغطًى باشتراك شهري)، والدورة الشهرية
القائمة تُرجَع كما هي فلا تُولَّد دورة جديدة — فيبقى إيراد أمر الشغل بلا
مسار، والقيود تظهر الاشتراك وحده.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from services.models import ServiceContract, ServiceOrder
from services.services import complete_contract, complete_order, create_invoice_from_orders
from services.tests import ServicesBase

FROZEN = datetime.date(2026, 12, 20)


class CompleteContractUnbilledOrderTests(ServicesBase):
    def _contract(self, *, billing_mode=ServiceContract.BillingMode.ONE_OFF):
        return ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد خدمة",
            status=ServiceContract.Status.ACTIVE,
            billing_mode=billing_mode,
            price=Decimal("600"),
            start_date=datetime.date(2026, 12, 1),
            end_date=datetime.date(2026, 12, 31),
        )

    def _done_order(self, contract, *, amount="2000"):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            contract=contract,
            title="أمر شغل منفذ",
            status=ServiceOrder.Status.IN_PROGRESS,
            amount=Decimal(amount),
            hourly_rate=Decimal("100"),
            order_date=datetime.date(2026, 12, 20),
            scheduled_date=datetime.date(2026, 12, 20),
            checklist=[{"title": "تنفيذ", "done": True}],
        )

    @override_settings(TEST_TODAY=FROZEN)
    def test_completion_refused_while_a_done_order_is_unbilled(self):
        contract = self._contract()
        order = self._done_order(contract)
        complete_order(order.pk, actual_hours="20", actor=self.admin)
        order.refresh_from_db()
        self.assertEqual(order.status, ServiceOrder.Status.DONE)
        self.assertIsNone(order.sales_invoice_id)

        with self.assertRaisesRegex(ValueError, "أوامر منفذة غير مفوترة"):
            complete_contract(contract.pk, actor=self.admin)
        contract.refresh_from_db()
        self.assertEqual(contract.status, ServiceContract.Status.ACTIVE)

    @override_settings(TEST_TODAY=FROZEN)
    def test_completion_allowed_once_the_order_is_invoiced(self):
        contract = self._contract()
        order = self._done_order(contract)
        complete_order(order.pk, actual_hours="20", actor=self.admin)
        invoice = create_invoice_from_orders(
            company=self.company,
            order_ids=[order.pk],
            invoice_date=datetime.date(2026, 12, 20),
            actor=self.admin,
        )
        order.refresh_from_db()
        self.assertEqual(order.sales_invoice_id, invoice.pk)

        completed = complete_contract(contract.pk, actor=self.admin)
        self.assertEqual(completed.status, ServiceContract.Status.COMPLETED)

    @override_settings(TEST_TODAY=FROZEN)
    def test_completion_allowed_when_there_are_no_orders(self):
        contract = self._contract()
        completed = complete_contract(contract.pk, actor=self.admin)
        self.assertEqual(completed.status, ServiceContract.Status.COMPLETED)

    @override_settings(TEST_TODAY=FROZEN)
    def test_cancelled_done_order_does_not_block_completion(self):
        contract = self._contract()
        order = self._done_order(contract)
        complete_order(order.pk, actual_hours="20", actor=self.admin)
        ServiceOrder.objects.filter(pk=order.pk).update(status=ServiceOrder.Status.CANCELLED)

        completed = complete_contract(contract.pk, actor=self.admin)
        self.assertEqual(completed.status, ServiceContract.Status.COMPLETED)
