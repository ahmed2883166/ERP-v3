"""٣١ ديسمبر — حارس عكس التحويل بعد صرف جزء من البضاعة (المسارين).

كان سكربت تشغيل خارجي (`run_reversal_guard`) بـ١٤ فحصًا. هنا نفس الفحوص
بنفس الأرقام داخل الـCI:

- `StockTransfer` (بين فرعين): عكس بعد بيع جزء من مخزن الوجهة يُرفض
  برسالة «لم تعد تكفي»، والرصيد لا يتغيّر بعد الرفض.
- `WarehouseTransfer` (داخل الفرع): نفس الحالة تُرفض برسالة «غير كافية للعكس».
- ضبط: تحويل بلا صرف يُعكس بنجاح وتعود كمية الوجهة.
"""

import datetime
from decimal import Decimal

from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockTransfer, StockTransferLine
from retail.services import (
    compute_invoice_totals,
    create_opening_stock,
    post_sales_invoice,
    receive_stock_transfer,
    reverse_stock_transfer,
    ship_stock_transfer,
)
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer, reverse_warehouse_transfer

from django.test import TestCase

TODAY = datetime.date(2026, 12, 20)


class TransferReversalGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, TODAY.year)
        self.branch2 = Branch.objects.create(company=self.company, name="فرع الوجهة", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="GUA", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="GUB", name="مخزن ب")
        self.wh_c = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="GUC", name="مخزن ج", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف الحارس",
            sku="GUARD-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل الحارس", opening_balance=Decimal("0")
        )
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            opening_date=TODAY,
            created_by=self.user,
        )

    # ---- أدوات -------------------------------------------------------

    def _stock_in(self, warehouse):
        return sum(
            (
                row.quantity
                for row in Stock.objects.filter(company=self.company, product=self.product, warehouse=warehouse)
            ),
            Decimal("0"),
        )

    def _sell_from(self, warehouse, qty):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=warehouse.branch,
            customer=self.customer,
            invoice_date=TODAY,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        compute_invoice_totals(invoice)
        invoice.save()
        post_sales_invoice(invoice, created_by=self.user, warehouse=warehouse)
        return invoice

    def _stock_transfer(self, number, qty):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=number,
            transfer_date=TODAY,
        )
        line = StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(str(qty)))
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": str(qty)}],
            receipt_date=TODAY,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        return transfer

    # ---- أ. تحويل بين فرعين -------------------------------------------

    def test_stock_transfer_reversal_is_refused_after_partial_sale(self):
        transfer = self._stock_transfer("TR-A", 5)
        self.assertEqual(self._stock_in(self.wh_c), Decimal("5.00"), "الوجهة ٥ بعد التحويل")

        self._sell_from(self.wh_c, 2)
        self.assertEqual(self._stock_in(self.wh_c), Decimal("3.00"), "٣ بعد بيع ٢ من الوجهة")

        with self.assertRaisesMessage(ValueError, "لم تعد تكفي"):
            reverse_stock_transfer(transfer, created_by=self.user, reason="إلغاء")

        self.assertEqual(self._stock_in(self.wh_c), Decimal("3.00"), "الرصيد لم يتغيّر بعد الرفض")

    def test_stock_transfer_reversal_without_consumption_succeeds(self):
        before = self._stock_in(self.wh_c)
        transfer = self._stock_transfer("TR-B", 2)

        reverse_stock_transfer(transfer, created_by=self.user, reason="إلغاء بلا صرف")

        self.assertEqual(self._stock_in(self.wh_c), before, "الوجهة رجعت لرصيدها قبل التحويل")

    # ---- ب. تحويل مخازن داخل الفرع ------------------------------------

    def test_warehouse_transfer_reversal_is_refused_after_partial_sale(self):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="WT-A",
            transfer_date=TODAY,
            created_by=self.user,
        )
        transfer.lines.create(product=self.product, quantity=Decimal("3"))
        post_warehouse_transfer(transfer, created_by=self.user)
        self.assertEqual(self._stock_in(self.wh_b), Decimal("3.00"), "الوجهة ٣ بعد تحويل المخازن")

        self._sell_from(self.wh_b, 1)
        self.assertEqual(self._stock_in(self.wh_b), Decimal("2.00"), "٢ بعد بيع ١ من الوجهة")

        with self.assertRaisesMessage(ValueError, "غير كافية للعكس"):
            reverse_warehouse_transfer(transfer, created_by=self.user, reason="إلغاء")

        self.assertEqual(self._stock_in(self.wh_b), Decimal("2.00"), "الرصيد لم يتغيّر بعد الرفض")
