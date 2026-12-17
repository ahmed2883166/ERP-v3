"""fixes29 G4: إجمالي تكلفة التسليم الفعلية لا يُعاد تكوينه من وحدة مقربة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import DeliveryNote, DeliveryNoteLine, Product, SalesOrder, SalesOrderLine
from retail.services import cancel_delivery_note, post_delivery_note
from retail.tests import make_company


class DeliveryTotalCostTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="G4",
            purchase_price=Decimal("0.10"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        # 999 × 0.10 + 1 × 0.13 = 100.03 على 1000 وحدة؛
        # تكلفة الوحدة المقربة 0.1000 وإعادة تكوينها تعطي 100.00.
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("999"),
            unit_cost=Decimal("0.10"),
            source_type="test",
            source_id="g4-a",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("0.13"),
            source_type="test",
            source_id="g4-b",
        )
        cls.order = SalesOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="SO-G4",
            order_date=datetime.date.today(),
            status=SalesOrder.Status.CONFIRMED,
        )
        cls.order_line = SalesOrderLine.objects.create(
            order=cls.order,
            product=cls.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.order.refresh_from_db()
        self.order_line.refresh_from_db()
        self.product.refresh_from_db()

    def _note(self, number):
        note = DeliveryNote.objects.create(
            company=self.company,
            branch=self.branch,
            sales_order=self.order,
            number=number,
            delivery_date=datetime.date.today(),
        )
        line = DeliveryNoteLine.objects.create(
            delivery_note=note,
            order_line=self.order_line,
            product=self.product,
            quantity=Decimal("1000"),
        )
        return note, line

    def test_cancel_deducts_actual_total_not_rounded_unit(self):
        note, line = self._note("DN-G4-1")
        post_delivery_note(note, created_by=self.user)
        line.refresh_from_db()
        self.order_line.refresh_from_db()
        self.assertEqual(line.total_cost, Decimal("100.03"))
        self.assertEqual(line.unit_cost, Decimal("0.1000"))
        self.assertEqual(self.order_line.delivered_cost, Decimal("100.03"))

        cancel_delivery_note(note, created_by=self.user)
        self.order_line.refresh_from_db()
        self.assertEqual(self.order_line.delivered_quantity, Decimal("0"))
        self.assertEqual(self.order_line.delivered_cost, Decimal("0"))

        # إعادة التسليم تبدأ من صفر نظيف وتعيد نفس الإجمالي الفعلي.
        note2, line2 = self._note("DN-G4-2")
        post_delivery_note(note2, created_by=self.user)
        line2.refresh_from_db()
        self.order_line.refresh_from_db()
        self.assertEqual(line2.total_cost, Decimal("100.03"))
        self.assertEqual(self.order_line.delivered_cost, Decimal("100.03"))
