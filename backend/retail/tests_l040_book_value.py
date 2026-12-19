"""L-040: القيمة الدفترية لكل صف مخزون تُصفّي فرق تقريب المتوسط.

العيب: `Stock` كان يحفظ الكمية والمتوسط المقرَّب لأربع خانات فقط، وكل صرف
يُقرَّب للقرش، فيبقى فرق دائم بين 1200 وقيمة المخزون الفرعية عند النفاد
(٣ وحدات بـ١٠٠: متوسط ٣٣٫٣٣٣٣، كل صرف ٣٣٫٣٣ ⇒ ٠٫٠١ معلّق).

العلاج: `Stock.book_value` يساوي مجموع ما رُحّل فعليًا على حساب المخزون
لهذا الصف، ويُصفَّر عند نفاد الكمية، فيمحو الفرق بدقة لا بتقدير.
"""

from decimal import Decimal

import datetime

from django.test import TestCase
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice
from retail.models import InventoryValuationAssessment, SalesInvoice, SalesInvoiceLine, StockTransfer, StockTransferLine
from retail.services import post_nrv_assessment, post_sales_invoice, post_stock_transfer, reverse_nrv_assessment

from retail.costing import (
    apply_nrv_write_down,
    consume_stock,
    receive_stock,
    restore_nrv_write_down,
    stock_value,
    transfer_stock,
)
from retail.models import Product, Stock
from reports.services import inventory_book_value_reconciliation
from retail.tests import make_company
from warehouses.models import Warehouse


class BookValueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.warehouse_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")

    def _product(self, sku, method="AVG"):
        # ``method`` كان يُمرَّر ولا يُستخدم، فكل منتجات الملف كانت FIFO
        # (افتراضي الموديل) رغم أسماء AVG — فتستهلك الطبقات لا المتوسط.
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method=method,
        )

    def _receive(self, product, quantity, unit_cost, warehouse=None):
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            warehouse=warehouse or self.warehouse,
        )

    def _stock(self, product, warehouse=None):
        return Stock.objects.get(branch=self.branch, product=product, warehouse=warehouse or self.warehouse)

    def test_consuming_every_unit_one_by_one_leaves_no_residue(self):
        product = self._product("BV-AVG")
        # ٣ وحدات بـ١٠٠ إجمالًا: متوسط ٣٣٫٣٣٣٣ وكل صرف ٣٣٫٣٣ — الحالة التي
        # تترك قرشًا معلّقًا قبل L-040.
        self._receive(product, "3", Decimal("100") / 3)
        self.assertEqual(self._stock(product).book_value, Decimal("100.00"))
        totals = []
        for _ in range(3):
            totals.append(
                consume_stock(
                    company=self.company,
                    branch=self.branch,
                    product=product,
                    quantity=Decimal("1"),
                    warehouse=self.warehouse,
                )
            )
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
        self.assertEqual(sum(totals, Decimal("0")), Decimal("100.00"))

    def test_two_receipts_at_different_costs_then_full_consumption_is_exact(self):
        product = self._product("BV-AVG2")
        self._receive(product, "3", "100")
        self._receive(product, "7", "110")
        stock = self._stock(product)
        self.assertEqual(stock.book_value, Decimal("1070.00"))
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=stock.quantity,
            warehouse=self.warehouse,
        )
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
        self.assertEqual(stock.average_cost, Decimal("0"))

    def test_partial_transfer_moves_the_value_and_leaves_the_rest(self):
        product = self._product("BV-TR")
        self._receive(product, "3", Decimal("100") / 3)
        total = transfer_stock(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            product=product,
            quantity=Decimal("1"),
            from_warehouse=self.warehouse,
            to_warehouse=self.warehouse_b,
        )
        source = self._stock(product)
        dest = self._stock(product, self.warehouse_b)
        self.assertEqual(source.quantity, Decimal("2"))
        self.assertEqual(dest.quantity, Decimal("1"))
        self.assertEqual((source.book_value + dest.book_value), Decimal("100.00"))
        self.assertEqual(dest.book_value, Decimal(str(total)).quantize(Decimal("0.01")))

    def test_nrv_write_down_and_reversal_keep_book_value_in_step(self):
        product = self._product("BV-NRV")
        self._receive(product, "10", "100")
        result = apply_nrv_write_down(
            company=self.company, branch=self.branch, product=product, nrv_per_unit=Decimal("80")
        )
        stock = self._stock(product)
        self.assertEqual(stock.book_value, Decimal("800.00"))
        self.assertEqual(Decimal(result["adjustment_amount"]), Decimal("200.00"))
        restore_nrv_write_down(
            company=self.company,
            branch=self.branch,
            product=product,
            snapshot=result["snapshot"],
            nrv_per_unit=Decimal("80"),
        )
        stock = self._stock(product)
        self.assertEqual(stock.book_value, Decimal("1000.00"))

    def test_fifo_book_value_matches_stock_value_after_full_consumption(self):
        product = self._product("BV-FIFO", method="FIFO")
        self._receive(product, "3", "100")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
        )
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("0.00"))

    def test_reconciliation_surfaces_the_difference_instead_of_hiding_it(self):
        """استلام بلا قيد مرحّل: المطابقة تُظهر الفرق كسطر مراجعة لا تُخفيه."""
        product = self._product("BV-REC")
        self._receive(product, "10", "100")
        report = inventory_book_value_reconciliation(self.company)
        row = next(r for r in report["branches"] if r["branch_id"] == self.branch.pk)
        self.assertEqual(Decimal(row["inventory_book_value"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["gl_1200_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["difference"]), Decimal("1000.00"))
        self.assertTrue(row["needs_review"])
        self.assertEqual(report["rows_needing_review"], 1)


class BookValueReconciliationScenarioTests(TestCase):
    """سيناريو كامل بقيود مرحّلة: استلام ← بيع ← تحويل بين فرعين ← NRV ← عكس.

    الثابت المعتمد (قرار المراجع): مجموع `book_value` لكل فرع = رصيد 1200
    للفرع نفسه، والفرق في تقرير المطابقة صفر بالقرش بعد كل المسارات.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = cls.company.branches.exclude(pk=cls.branch.pk).first()
        if cls.branch2 is None:
            from core.models import Branch

            cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ب")
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورد", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)

    def setUp(self):
        self.today = datetime.date.today()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مطابقة",
            sku="BV-REC-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="AVG",
        )

    def _purchase(self, quantity="10", unit_cost="100"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-BV-{quantity}-{unit_cost}",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

    def _sell(self, quantity="2", price="150"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"SI-BV-{quantity}",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)

    def _transfer(self, quantity="3"):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-BV-{quantity}",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(quantity))
        post_stock_transfer(transfer, created_by=self.user)

    def _assert_reconciled(self):
        report = inventory_book_value_reconciliation(self.company)
        self.assertEqual(Decimal(report["difference"]), Decimal("0.00"), report)
        for row in report["branches"]:
            self.assertEqual(Decimal(row["difference"]), Decimal("0.00"), row)
            self.assertFalse(row["needs_review"], row)
        return report

    def test_full_scenario_leaves_zero_difference(self):
        self._purchase()
        self._assert_reconciled()
        self._sell()
        self._assert_reconciled()
        self._transfer()
        self._assert_reconciled()

        assessment = post_nrv_assessment(
            InventoryValuationAssessment.objects.create(
                company=self.company,
                branch=self.branch2,
                product=self.product,
                number="NRV-BV-1",
                assessment_date=self.today,
                nrv_per_unit=Decimal("80"),
            ),
            created_by=self.user,
        )
        self.assertGreater(assessment.adjustment_amount, Decimal("0"))
        self._assert_reconciled()

        reverse_nrv_assessment(assessment, created_by=self.user)
        self._assert_reconciled()
