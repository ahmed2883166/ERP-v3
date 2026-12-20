"""التاريخ المحاسبي للإنجاز (completed_date) — فصل لحظة التسجيل عن تاريخ التنفيذ.

الحالة اللي دفعت للحقل: أمر اتنفّذ ١٠ يناير واتسجّل ٣١ يناير. قبل الحقل كان
`completed_at` هو المصدر الوحيد، فتكلفة الخامات تنزل شهر التسجيل والإيراد
شهر الفاتورة، وحارس «لا إيراد قبل التنفيذ» يقارن بلحظة التسجيل.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from services.models import ServiceOrder
from services.services import complete_order, create_invoice_from_orders, reopen_order
from services.tests import ServicesBase

FROZEN = datetime.date(2026, 3, 31)


class CompletedDateTests(ServicesBase):
    def _order(self, *, order_date=datetime.date(2026, 1, 5), scheduled=datetime.date(2026, 1, 8), amount="100"):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="أمر شغل",
            status=ServiceOrder.Status.IN_PROGRESS,
            amount=Decimal(amount),
            hourly_rate=Decimal("0"),
            order_date=order_date,
            scheduled_date=scheduled,
            checklist=[{"title": "فحص", "done": True}],
        )

    @override_settings(TEST_TODAY=FROZEN)
    def test_completion_defaults_to_central_clock_not_real_date(self):
        order = complete_order(self._order().pk, actual_hours="1", actor=self.admin)
        self.assertEqual(order.completed_date, FROZEN)
        # اللحظة الحقيقية تبقى حقيقية: هي للتدقيق لا للمحاسبة.
        self.assertNotEqual(order.completed_at.date(), FROZEN)

    @override_settings(TEST_TODAY=FROZEN)
    def test_accounting_date_is_what_the_invoice_guard_compares(self):
        order = self._order()
        completed = complete_order(
            order.pk, actual_hours="1", completed_date=datetime.date(2026, 1, 10), actor=self.admin
        )
        self.assertEqual(completed.completed_date, datetime.date(2026, 1, 10))
        # فاتورة في يناير بعد الإنجاز: مقبولة.
        invoice = create_invoice_from_orders(
            company=self.company,
            order_ids=[order.pk],
            invoice_date=datetime.date(2026, 1, 15),
            actor=self.admin,
        )
        self.assertEqual(invoice.invoice_date, datetime.date(2026, 1, 15))

    @override_settings(TEST_TODAY=FROZEN)
    def test_invoice_before_accounting_completion_date_is_rejected(self):
        order = self._order()
        complete_order(order.pk, actual_hours="1", completed_date=datetime.date(2026, 1, 10), actor=self.admin)
        with self.assertRaisesMessage(ValueError, "لا إيراد خدمة قبل تنفيذها"):
            create_invoice_from_orders(
                company=self.company,
                order_ids=[order.pk],
                invoice_date=datetime.date(2026, 1, 5),
                actor=self.admin,
            )

    @override_settings(TEST_TODAY=FROZEN)
    def test_future_completion_date_is_rejected(self):
        order = self._order()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            complete_order(
                order.pk, actual_hours="1", completed_date=FROZEN + datetime.timedelta(days=1), actor=self.admin
            )

    @override_settings(TEST_TODAY=FROZEN)
    def test_completion_before_order_date_is_rejected(self):
        order = self._order(order_date=datetime.date(2026, 1, 5), scheduled=datetime.date(2026, 1, 8))
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ الأمر"):
            complete_order(order.pk, actual_hours="1", completed_date=datetime.date(2026, 1, 4), actor=self.admin)

    @override_settings(TEST_TODAY=FROZEN)
    def test_reopen_clears_the_accounting_date(self):
        order = self._order()
        complete_order(order.pk, actual_hours="1", completed_date=datetime.date(2026, 1, 10), actor=self.admin)
        reopened = reopen_order(order.pk, actor=self.admin)
        self.assertIsNone(reopened.completed_date)
        self.assertIsNone(reopened.completed_at)
