"""fixes29 G9: توزيع خصم أمر البيع على الفواتير الجزئية."""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product, SalesOrder, SalesOrderLine
from retail.services import compute_order_totals, convert_order_to_invoice
from retail.tests import make_company


class ConvertOrderDiscountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            sku="G9-1",
            name="صنف",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls._seq = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _order(self, *, discount, lines):
        self._seq += 1
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"SO-G9-{self._seq}",
            order_date=datetime.date(2026, 12, 8),
            status=SalesOrder.Status.CONFIRMED,
            discount_total=Decimal(discount),
        )
        created = []
        for quantity, invoiced, price, tax_rate in lines:
            created.append(
                SalesOrderLine.objects.create(
                    order=order,
                    product=self.product,
                    quantity=Decimal(quantity),
                    unit_price=Decimal(price),
                    tax_rate=Decimal(tax_rate),
                )
            )
        compute_order_totals(order)
        order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        # «نصف مفوتر» يُصنع بتحويل حقيقي لا بكتابة invoiced_quantity مباشرة:
        # الحارس يطابق المحجوز على فواتير التحويل المثبتة، فالكتابة اليدوية
        # تُنتج حالة لا وجود لها في التطبيق.
        for line, (_, invoiced, _, _) in zip(created, lines):
            if Decimal(invoiced) > 0:
                convert_order_to_invoice(order, quantities={line.pk: Decimal(invoiced)})
        return order

    def test_full_conversion_keeps_full_discount_in_both_fields(self):
        order = self._order(discount="1000", lines=[("100", "0", "100", "14")])
        invoice = convert_order_to_invoice(order, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("10000.00"))
        self.assertEqual(invoice.discount_total, Decimal("1000.00"))
        self.assertEqual(invoice.discount_total_fc, Decimal("1000.00"))
        self.assertEqual(invoice.tax_total, Decimal("1260.00"))
        self.assertEqual(invoice.total, Decimal("10260.00"))
        self.assertEqual(invoice.total_fc, Decimal("10260.00"))

    def test_second_half_invoice_gets_half_discount_only(self):
        # النصف الأول فُوتر قبلًا: فاتورة النصف الثاني تحمل 500 لا 1000.
        order = self._order(discount="1000", lines=[("100", "50", "100", "0")])
        invoice = convert_order_to_invoice(order, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("5000.00"))
        self.assertEqual(invoice.discount_total, Decimal("500.00"))
        self.assertEqual(invoice.discount_total_fc, Decimal("500.00"))
        self.assertEqual(invoice.total, Decimal("4500.00"))

    def test_remainder_is_exact_to_the_cent(self):
        # خصم 100 على 300: حصة الثلث الأول 33.33، والباقي 66.67 بالضبط.
        order = self._order(discount="100", lines=[("3", "1", "100", "0")])
        invoice = convert_order_to_invoice(order, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.discount_total, Decimal("66.67"))
        self.assertEqual(invoice.discount_total_fc, Decimal("66.67"))
        self.assertEqual(Decimal("33.33") + invoice.discount_total, Decimal("100.00"))
        self.assertEqual(invoice.total, Decimal("133.33"))

    def test_share_follows_value_not_quantity(self):
        # بند غالٍ فُوتر كله وبند رخيص متبقٍ: الحصة بنسبة القيمة.
        other = Product.objects.create(
            company=self.company,
            sku="G9-2",
            name="صنف آخر",
            purchase_price=Decimal("5"),
            sale_price=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        order = self._order(discount="1000", lines=[("10", "0", "900", "0")])
        expensive = order.lines.get()
        SalesOrderLine.objects.create(
            order=order,
            product=other,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
        )
        compute_order_totals(order)
        order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        # البند الغالي فُوتر كله أولًا بتحويل حقيقي — الحارس يطابق المحجوز
        # على فواتير التحويل المثبتة، فالكتابة اليدوية تُنتج حالة غير موجودة.
        convert_order_to_invoice(order, quantities={expensive.pk: Decimal("10")}, created_by=self.user)
        invoice = convert_order_to_invoice(order, created_by=self.user)
        invoice.refresh_from_db()
        # القيمة الكلية 10000 والمتبقي 1000، فالحصة 100.
        self.assertEqual(invoice.subtotal, Decimal("1000.00"))
        self.assertEqual(invoice.discount_total, Decimal("100.00"))
        self.assertEqual(invoice.discount_total_fc, Decimal("100.00"))
