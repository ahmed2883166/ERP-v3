"""تأكيد أمر بيع متزامن لا يحجز مرتين (١ يناير).

`reserve_sales_order` كانت تقرأ الحجوزات القائمة ثم تُنشئ بلا قفل على الأمر،
و`confirm` في الواجهة يقرأ الحالة بلا قفل أيضًا. تأكيدان متزامنان يعدّيان
فحص DRAFT ويحجزان مرتين: الكمية المحجوزة تتضاعف والمتاح يقل بلا أي بيع.
"""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase

from contracting.tests_concurrency import run_concurrent
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesOrder, SalesOrderLine, SalesOrderReservation
from retail.services import reserve_sales_order
from retail.tests import make_company


class ReserveOrderLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل حجز", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف حجز",
            sku="RSV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("150"),
        )

    def test_two_concurrent_reservations_create_one_row_per_line(self):
        order_id = self.order.pk

        results = run_concurrent(lambda: reserve_sales_order(SalesOrder.objects.get(pk=order_id)), count=2)

        self.assertTrue(all(status == "ok" for status, _ in results), results)
        rows = SalesOrderReservation.objects.filter(order_id=order_id, released=False)
        self.assertEqual(rows.count(), 1, f"حجز واحد لكل بند مهما تزامن التأكيد — العدد الفعلي {rows.count()}")
        self.assertEqual(rows.get().quantity, Decimal("10.000"), "الكمية المحجوزة لا تتضاعف")
