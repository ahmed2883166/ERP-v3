"""fixes13-R: مطابقة المخزون والتكلفة FIFO/AVG مع حساب 1200.

سيناريو واحد لكل طريقة: استلامان بفاتورتي شراء، تحويل بين مخزنين،
بيع (صرف)، ثم جرد بعجز وحدة. بعد كل مرحلة يجب أن تساوي قيمة
المخزون الدفترية رصيد حساب المخزون 1200 في الأستاذ، وأن تكون
تكلفة البضاعة المباعة (5000) وفرق الجرد (5200) بالأرقام الصحيحة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum

from core.models import User
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.costing import stock_value
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockCountLine, StockCountSession
from retail.services import (
    approve_count_session,
    post_sales_invoice,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer


def _gl(company, code):
    return JournalLine.objects.filter(entry__company=company, account=get_account(company, code)).aggregate(
        net=Sum("debit") - Sum("credit")
    )["net"] or Decimal("0")


class InventoryCostReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = User.objects.create_user(
            username="approver", password="x", company=cls.company, branch=cls.branch
        )
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.customer.refresh_from_db()
        self.supplier.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def _product(self, method):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {method}",
            sku=f"REC-{method}",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method=method,
        )

    def _buy(self, product, number, qty, unit_cost):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return post_purchase_invoice(invoice, user=self.user)

    def _sell(self, product, qty):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{product.sku}",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _transfer(self, product, qty):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number=f"WT-{product.sku}",
            transfer_date=self.today,
        )
        transfer.lines.create(product=product, quantity=Decimal(qty))
        return post_warehouse_transfer(transfer, created_by=self.user)

    def _count_shortage_one(self, product):
        session = StockCountSession.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"CNT-{product.sku}",
            count_date=self.today,
        )
        line = StockCountLine.objects.create(session=session, product=product)
        start_count_session(session)
        line.refresh_from_db()
        save_counted_quantities(
            session,
            counts=[{"line_id": line.pk, "counted_quantity": str(line.system_quantity - 1)}],
        )
        submit_count_session(session)
        return approve_count_session(session, created_by=self.approver)

    def _qty(self, product, warehouse):
        return Stock.objects.get(branch=self.branch, warehouse=warehouse, product=product).quantity

    def _assert_reconciled(self, product, expected_value):
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal(expected_value))
        self.assertEqual(_gl(self.company, "1200"), Decimal(expected_value))

    def test_fifo_receipts_transfer_issue_count_reconcile_to_gl(self):
        product = self._product("FIFO")
        # استلامان: 10×50 + 10×70 = 1,200 في المخزن الافتراضي أ.
        self._buy(product, "PI-FIFO-1", "10", "50")
        self._buy(product, "PI-FIFO-2", "10", "70")
        self._assert_reconciled(product, "1200.00")
        self.assertEqual(self._qty(product, self.wh_a), Decimal("20"))

        # تحويل 12 إلى ب: أقدم الطبقات 10×50 + 2×70 = 640؛ الإجمالي ثابت.
        self._transfer(product, "12")
        self.assertEqual(self._qty(product, self.wh_a), Decimal("8"))
        self.assertEqual(self._qty(product, self.wh_b), Decimal("12"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_a), Decimal("560.00"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("640.00"))
        self._assert_reconciled(product, "1200.00")

        # بيع 5 من أ (المتبقي فيه 8×70): تكلفة مباعة 350.
        self._sell(product, "5")
        self.assertEqual(_gl(self.company, "5000"), Decimal("350.00"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("3"))
        self._assert_reconciled(product, "850.00")

        # جرد: دفتري 15، معدود 14 — عجز وحدة من أ بتكلفة 70 على 5200.
        self._count_shortage_one(product)
        self.assertEqual(_gl(self.company, "5200"), Decimal("70.00"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("2"))
        self.assertEqual(self._qty(product, self.wh_b), Decimal("12"))
        self._assert_reconciled(product, "780.00")

    def test_avg_receipts_transfer_issue_count_reconcile_to_gl(self):
        product = self._product("AVG")
        # استلامان: 10×50 + 10×70 → متوسط 60، قيمة 1,200.
        self._buy(product, "PI-AVG-1", "10", "50")
        self._buy(product, "PI-AVG-2", "10", "70")
        self._assert_reconciled(product, "1200.00")
        stock_a = Stock.objects.get(branch=self.branch, warehouse=self.wh_a, product=product)
        self.assertEqual(stock_a.average_cost, Decimal("60.0000"))

        # تحويل 12 إلى ب بالمتوسط 60 = 720؛ أ يبقى 8×60 = 480.
        self._transfer(product, "12")
        self.assertEqual(self._qty(product, self.wh_a), Decimal("8"))
        self.assertEqual(self._qty(product, self.wh_b), Decimal("12"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_a), Decimal("480.00"))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh_b), Decimal("720.00"))
        self._assert_reconciled(product, "1200.00")

        # بيع 5 من أ بالمتوسط 60: تكلفة مباعة 300.
        self._sell(product, "5")
        self.assertEqual(_gl(self.company, "5000"), Decimal("300.00"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("3"))
        self._assert_reconciled(product, "900.00")

        # جرد: دفتري 15، معدود 14 — عجز وحدة بالمتوسط 60 على 5200.
        self._count_shortage_one(product)
        self.assertEqual(_gl(self.company, "5200"), Decimal("60.00"))
        self.assertEqual(self._qty(product, self.wh_a), Decimal("2"))
        self.assertEqual(self._qty(product, self.wh_b), Decimal("12"))
        self._assert_reconciled(product, "840.00")
