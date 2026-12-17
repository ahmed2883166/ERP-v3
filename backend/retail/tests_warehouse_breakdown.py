"""هوية المخزن في تفصيل شرائح التكلفة (breakdown).

شريحة بلا layer_id (AVG/STD/مخزون قديم بلا طبقات) أو طبقتها
حُذفت كانت تعود عند العكس إلى المخزن الافتراضي لا مخزن الصرف —
بيع 5 من مخزن ب ثم عكسه كان يودعها في مخزن أ الافتراضي. الآن كل
شريحة محفوظة تحمل warehouse_id مخزن الصرف، والعكس/المرتجع/عكس
المرتجع يستخدمه بعينه. التفصيل القديم بلا warehouse_id يبقى
على السلوك السابق (الافتراضي) توافقًا للخلف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import (
    allocate_breakdown,
    consume_stock_detail,
    receive_stock,
    restore_stock_layers,
    subtract_breakdowns,
)
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockCostLayer,
)
from retail.services import (
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice,
    reverse_sales_return,
)
from retail.tests import make_company
from warehouses.models import Warehouse


def _product(company, sku, method="AVG"):
    return Product.objects.create(
        company=company,
        name=f"صنف {sku}",
        sku=sku,
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
        cost_method=method,
    )


class WarehouseBreakdownTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        # أ هو الافتراضي — أي انحراف عند العكس يظهر فيه فورًا.
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def _receive(self, product, qty, cost, warehouse):
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"{product.sku}-{warehouse.code}-{qty}-{cost}",
            warehouse=warehouse,
        )

    def _qty(self, product, warehouse):
        stock = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=product).first()
        return stock.quantity if stock else Decimal("0")

    def _posted_invoice(self, product, qty, number):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method="CREDIT",
            status="APPROVED",
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(str(qty)),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user, warehouse=self.wh_b)

    def test_avg_sale_from_b_reverse_restores_b_not_default_a(self):
        product = _product(self.company, "WB-AVG")
        self._receive(product, 10, 50, self.wh_a)
        self._receive(product, 10, 70, self.wh_b)
        invoice = self._posted_invoice(product, 5, "INV-WB-AVG")
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))
        self.assertEqual(self._qty(product, self.wh_b), Decimal("5"))
        # الشريحة المحفوظة تحمل مخزن الصرف رغم غياب layer_id (AVG).
        breakdown = invoice.lines.first().layer_breakdown
        self.assertEqual(len(breakdown), 1)
        self.assertIsNone(breakdown[0]["layer_id"])
        self.assertEqual(breakdown[0]["warehouse_id"], self.wh_b.pk)

        reverse_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(self._qty(product, self.wh_b), Decimal("10"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))

    def test_avg_return_and_return_reversal_stay_in_b(self):
        product = _product(self.company, "WB-RET")
        self._receive(product, 10, 50, self.wh_a)
        self._receive(product, 10, 70, self.wh_b)
        invoice = self._posted_invoice(product, 4, "INV-WB-RET")
        self.assertEqual(self._qty(product, self.wh_b), Decimal("6"))

        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="RET-WB-1",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        self.assertEqual(self._qty(product, self.wh_b), Decimal("8"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))
        # تخصيص المرتجع الجزئي حمل warehouse_id معه.
        self.assertEqual(ret.lines.first().layer_breakdown[0]["warehouse_id"], self.wh_b.pk)

        # عكس المرتجع يخصم من ب بعينه (شريحة بلا layer_id).
        reverse_sales_return(ret, created_by=self.user)
        self.assertEqual(self._qty(product, self.wh_b), Decimal("6"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))

    def test_legacy_no_layer_stock_restores_to_its_warehouse(self):
        # مخزون FIFO قديم بلا طبقات في المخزنين — الصرف من ب شريحته
        # بلا layer_id، والعكس يجب أن يعود لب لا للافتراضي أ.
        product = _product(self.company, "WB-LEGACY", method="FIFO")
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=self.wh_a, product=product, quantity=Decimal("10")
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=self.wh_b, product=product, quantity=Decimal("10")
        )
        _total, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            source_type="test",
            source_id="legacy-b",
            warehouse=self.wh_b,
        )
        self.assertIsNone(breakdown[0]["layer_id"])
        self.assertEqual(breakdown[0]["warehouse_id"], self.wh_b.pk)
        self.assertEqual(self._qty(product, self.wh_b), Decimal("5"))

        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=product,
            breakdown=breakdown,
            source_type="test",
            source_id="legacy-b-reverse",
        )
        self.assertEqual(self._qty(product, self.wh_b), Decimal("10"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))

    def test_vanished_layer_restores_to_stored_warehouse(self):
        product = _product(self.company, "WB-VANISH", method="FIFO")
        self._receive(product, 10, 50, self.wh_a)
        self._receive(product, 10, 70, self.wh_b)
        _total, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            source_type="test",
            source_id="vanish-b",
            warehouse=self.wh_b,
        )
        self.assertEqual(breakdown[0]["warehouse_id"], self.wh_b.pk)
        # الطبقة المستهلَكة حُذفت بعد الصرف.
        StockCostLayer.objects.filter(pk=breakdown[0]["layer_id"]).delete()

        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=product,
            breakdown=breakdown,
            source_type="test",
            source_id="vanish-b-reverse",
        )
        self.assertEqual(self._qty(product, self.wh_b), Decimal("10"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))
        # الطبقة البديلة أُنشئت في ب لا في الافتراضي أ.
        self.assertTrue(
            StockCostLayer.objects.filter(warehouse=self.wh_b, product=product, quantity=Decimal("5")).exists()
        )

    def test_explicit_null_warehouse_restores_to_legacy_null_row(self):
        # warehouse_id=None صريحة = الصف القديم بلا مخزن، حتى مع
        # وجود مخزن افتراضي — لا تنحرف الكمية إليه.
        product = _product(self.company, "WB-NULL")
        self._receive(product, 10, 50, self.wh_a)
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=product,
            breakdown=[{"layer_id": None, "warehouse_id": None, "quantity": "3", "unit_cost": "50"}],
            source_type="test",
            source_id="null-row",
        )
        self.assertEqual(self._qty(product, None), Decimal("3"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("10"))

    def test_old_breakdown_without_warehouse_id_falls_back_to_default(self):
        # توافق للخلف: تفصيل قديم بلا مفتاح warehouse_id يبقى على
        # السلوك السابق (المخزن الافتراضي).
        product = _product(self.company, "WB-OLD")
        self._receive(product, 10, 50, self.wh_a)
        restore_stock_layers(
            company=self.company,
            branch=self.branch,
            product=product,
            breakdown=[{"layer_id": None, "quantity": "3", "unit_cost": "50"}],
            source_type="test",
            source_id="old-breakdown",
        )
        self.assertEqual(self._qty(product, self.wh_a), Decimal("13"))

    def test_allocate_and_subtract_preserve_warehouse(self):
        breakdown = [
            {"layer_id": None, "warehouse_id": self.wh_b.pk, "quantity": "5", "unit_cost": "70"},
        ]
        taken, remaining = allocate_breakdown(breakdown, Decimal("2"))
        self.assertEqual(taken[0]["warehouse_id"], self.wh_b.pk)
        self.assertEqual(remaining[0]["warehouse_id"], self.wh_b.pk)
        left = subtract_breakdowns(breakdown, taken)
        self.assertEqual(left[0]["warehouse_id"], self.wh_b.pk)
        self.assertEqual(Decimal(left[0]["quantity"]), Decimal("3"))
        # مرتجع من مخزن آخر بنفس التكلفة لا يأكل شريحة ب.
        other = [{"layer_id": None, "warehouse_id": self.wh_a.pk, "quantity": "2", "unit_cost": "70"}]
        self.assertEqual(Decimal(subtract_breakdowns(breakdown, other)[0]["quantity"]), Decimal("5"))
