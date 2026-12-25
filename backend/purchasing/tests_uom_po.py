"""وحدات القياس على بند أمر الشراء وإذن الاستلام (٢٢ ديسمبر ٢٠٢٦).

المطلوب: أمر شراء بالكرتونة يُدخل ويُحفظ بمعامله، والاستلام يجوز بوحدة
تخالف وحدة الأمر (١٢٠ قطعة على أمر بـ١٠ كراتين) — والمقارنة مع «المتبقي»
بالوحدة الأساسية، والمخزون والتكلفة بالوحدة الأساسية، والأرقام المالية
على السطر بوحدة الإدخال كما أدخلها المستخدم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
)
from purchasing.tests import make_approver, make_company
from retail.models import (
    Product,
    ProductUnit,
    Stock,
    StockCostLayer,
    UnitOfMeasure,
)


class PurchaseOrderUnitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد وحدات الأوامر", opening_balance=0)
        cls.today = datetime.date.today()
        cls.piece = UnitOfMeasure.objects.create(company=cls.company, name="قطعة")
        cls.carton = UnitOfMeasure.objects.create(company=cls.company, name="كرتونة")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أمر بالكرتونة",
            sku="PO-UOM-1",
            unit="قطعة",
            base_unit=cls.piece,
            purchase_price=Decimal("8.3333"),
            sale_price=Decimal("12"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.product_unit = ProductUnit.objects.create(
            product=cls.product,
            unit=cls.carton,
            factor=Decimal("12"),
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    # ------------------------------------------------------------ مساعدات
    def _stock_qty(self):
        rows = Stock.objects.filter(branch=self.branch, product=self.product)
        return sum((r.quantity for r in rows), Decimal("0"))

    def _order(self, *, qty="10", unit_cost="100", unit=None, approve=True):
        line = {"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": "0"}
        if unit is not None:
            line["unit"] = unit.pk
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [line],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = PurchaseOrder.objects.get(pk=resp.data["id"])
        if approve:
            self.client.force_authenticate(user=self.approver)
            approved = self.client.post(f"/api/purchasing/orders/{order.pk}/approve/", {}, format="json")
            self.client.force_authenticate(user=self.user)
            self.assertEqual(approved.status_code, 200, approved.content)
            order.refresh_from_db()
        return order

    def _grn(self, order, *, qty, unit=None):
        line = {"purchase_order_line": order.lines.get().pk, "received_quantity": qty}
        if unit is not None:
            line["unit"] = unit.pk
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "received_by_name": "أمين المخزن",
                "lines": [line],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return GoodsReceiptNote.objects.get(pk=resp.data["id"])

    def _post_grn(self, grn):
        return self.client.post(f"/api/purchasing/goods-receipts/{grn.pk}/post/", {}, format="json")

    # ------------------------------------------------------------ الاختبارات
    def test_order_line_saves_unit_and_factor(self):
        """أمر بالكرتونة: الوحدة والمعامل يُحفظان، والمال يبقى بوحدة الإدخال."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        line = order.lines.get()
        self.assertEqual(line.unit_id, self.carton.pk)
        self.assertEqual(line.unit_factor, Decimal("12"))
        # ١٠ كراتين = ١٢٠ قطعة بالوحدة الأساسية
        self.assertEqual(line.base_quantity(), Decimal("120.000"))
        # المال كما أدخله المستخدم: ١٠ × ١٠٠ لا ١٢٠ × ١٠٠
        self.assertEqual(line.line_total, Decimal("1000.00"))
        self.assertEqual(order.total, Decimal("1000.00"))

    def test_unknown_unit_on_order_line_refused(self):
        other = UnitOfMeasure.objects.create(company=self.company, name="صندوق")
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "1",
                        "unit": other.pk,
                        "unit_cost": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_receipt_in_pieces_against_carton_order(self):
        """أمر ١٠ كراتين + استلام ١٢٠ قطعة = استلام كامل، والمخزون ١٢٠ قطعة."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        grn = self._grn(order, qty="120", unit=self.piece)
        self.assertEqual(grn.lines.get().unit_id, self.piece.pk)
        self.assertEqual(grn.lines.get().unit_factor, Decimal("1"))

        resp = self._post_grn(grn)
        self.assertEqual(resp.status_code, 200, resp.content)

        # المخزون بالوحدة الأساسية: ١٢٠ قطعة
        self.assertEqual(self._stock_qty(), Decimal("120.000"))
        # التكلفة الأساسية بدقتها الكاملة: ١٠٠ ÷ ١٢ = ٨٫٣٣٣٣٣٣ للقطعة،
        # والتقريب للقرش على إجمالي الاستلام: ١٢٠ × ٨٫٣٣٣٣٣٣ = ١٠٠٠٫٠٠
        # بالضبط — لا ٩٩٩٫٦٠ ولا أي فرق يُرحَّل على ٥١٠٠.
        grl = grn.lines.get()
        self.assertEqual(grl.unit_cost, Decimal("8.33"))  # سعر العرض بوحدة الاستلام
        self.assertEqual(grl.base_unit_cost(), Decimal("8.333333"))
        layers_total = sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=self.product)),
            Decimal("0"),
        ).quantize(Decimal("0.01"))
        self.assertEqual(layers_total, Decimal("1000.00"))

        # المستلم على بند الأمر بوحدة الأمر: ١٢٠ قطعة = ١٠ كراتين
        order.refresh_from_db()
        pol = order.lines.get()
        self.assertEqual(pol.received_quantity, Decimal("10.000"))
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)

    def test_receipt_over_remaining_refused(self):
        """١٣٠ قطعة على أمر بـ١٢٠ قطعة (١٠ كراتين) تُرفض."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        grn = self._grn(order, qty="130", unit=self.piece)
        resp = self._post_grn(grn)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتجاوز المتبقي", str(resp.data))
        # لم يدخل مخزون ولم تُحدَّث كميات الأمر
        self.assertEqual(self._stock_qty(), Decimal("0"))
        order.refresh_from_db()
        self.assertEqual(order.lines.get().received_quantity, Decimal("0"))

    def test_receipt_in_order_unit_still_works(self):
        """الاستلام بوحدة الأمر نفسها (١٠ كراتين) يعطي نفس النتيجة."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        grn = self._grn(order, qty="10", unit=self.carton)
        resp = self._post_grn(grn)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock_qty(), Decimal("120.000"))
        # بوحدة الأمر نفسها: التكلفة ١٠٠ × ١٠ = ١٠٠٠ بلا أي تقريب
        layers_total = sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=self.product)),
            Decimal("0"),
        ).quantize(Decimal("0.01"))
        self.assertEqual(layers_total, Decimal("1000.00"))
        order.refresh_from_db()
        self.assertEqual(order.lines.get().received_quantity, Decimal("10.000"))

    def test_legacy_order_without_unit_still_works(self):
        """أمر قديم بلا وحدة: معامله ١ وأرقامه كما كانت قبل الهجرة."""
        order = self._order(qty="10", unit_cost="50", unit=None)
        pol = order.lines.get()
        self.assertIsNone(pol.unit_id)
        self.assertEqual(pol.unit_factor, Decimal("1"))
        self.assertEqual(pol.base_quantity(), Decimal("10.000"))

        grn = self._grn(order, qty="10")
        resp = self._post_grn(grn)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock_qty(), Decimal("10.000"))
        order.refresh_from_db()
        self.assertEqual(order.lines.get().received_quantity, Decimal("10.000"))

    def test_partial_receipt_in_pieces_keeps_order_partial(self):
        """٦٠ قطعة على أمر بـ١٢٠: الأمر يبقى استلامًا جزئيًا، والمتبقي ٦٠."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        grn = self._grn(order, qty="60", unit=self.piece)
        self.assertEqual(self._post_grn(grn).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIAL)
        self.assertEqual(order.lines.get().received_quantity, Decimal("5.000"))

        # استلام ٦٠ أخرى يكمّل، و٧٠ بعدها يتجاوز
        grn2 = self._grn(order, qty="60", unit=self.piece)
        self.assertEqual(self._post_grn(grn2).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)

    def test_invoice_after_piece_receipt_reports_order_units(self):
        """بعد استلام ١٢٠ قطعة وفوترتها: المفوتر ١٠ كراتين على بند الأمر."""
        order = self._order(qty="10", unit_cost="100", unit=self.carton)
        grn = self._grn(order, qty="120", unit=self.piece)
        self.assertEqual(self._post_grn(grn).status_code, 200)
        grl = grn.lines.get()

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-UOM-1",
            invoice_date=self.today,
        )
        # الفاتورة تصل بسعر المورّد: ١٠ كراتين × ١٠٠ (لا ١٢٠ × ٨٫٣٣)
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grl,
            quantity=Decimal("10"),
            unit=self.carton,
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        resp = self.client.post(f"/api/purchasing/invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        grl.refresh_from_db()
        self.assertEqual(grl.invoiced_quantity, Decimal("120.000"))
        # المستلم غير المفوتر صفر (بالوحدة الأساسية)
        self.assertEqual(grl.uninvoiced_quantity, Decimal("0.000"))

        resp = self.client.get(f"/api/purchasing/orders/{order.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        line = resp.data["lines"][0]
        # العرض بوحدة بند الأمر: مفوتر ١٠ كراتين، غير مفوتر صفر
        self.assertEqual(Decimal(line["invoiced_quantity"]), Decimal("10.000"))
        self.assertEqual(Decimal(line["uninvoiced_quantity"]), Decimal("0.000"))
