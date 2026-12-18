"""دورة مخزون كاملة كما يعملها عميل حقيقي — قسم التجارة.

استلام شراء → تحويل بين مخزنين → جرد (عدّ + اعتماد) → تسوية مخزون →
بيع (تكلفة البضاعة المباعة) → تقرير المخزون.

الشرط الحاكم في كل خطوة: قيمة المخزون (محرك التكلفة) = رصيد 1200 في
الدفتر = إجمالي تقرير المخزون. أي انحراف بين الثلاثة يعني دفترًا لا
يطابق الواقع، وهو أخطر ما يمكن أن يمرّ بصمت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reports.services import stock_report
from retail.costing import stock_value
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    Stock,
    StockAdjustment,
    StockAdjustmentLine,
    StockCountLine,
    StockCountSession,
    StockTransfer,
    StockTransferLine,
)
from retail.services import (
    approve_count_session,
    post_sales_invoice,
    post_stock_adjustment,
    post_stock_transfer,
    save_counted_quantities,
    start_count_session,
    submit_count_session,
)
from retail.tests import make_company
from warehouses.models import Warehouse


class FullInventoryCycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف دورة",
            sku="CYCLE-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()
        cls.warehouse_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.warehouse_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()
        self.warehouse_a.refresh_from_db()
        self.warehouse_b.refresh_from_db()

    def _gl_1200(self):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, "1200"))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _report_total(self):
        return Decimal(stock_report(self.company, self.branch.pk)["total_value"])

    def _assert_three_way(self, expected, label):
        value = stock_value(self.company, self.branch, self.product)
        self.assertEqual(value, Decimal(expected), f"قيمة المخزون بعد {label}")
        self.assertEqual(self._gl_1200(), Decimal(expected), f"رصيد 1200 بعد {label}")
        self.assertEqual(self._report_total(), Decimal(expected), f"تقرير المخزون بعد {label}")

    def test_full_cycle_keeps_stock_gl_and_report_in_step(self):
        # 1) استلام شراء: 10 × 50
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=self.supplier, invoice_date=self.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self._assert_three_way("500", "استلام الشراء")

        # 2) تحويل 4 إلى المخزن ب
        transfer = StockTransfer.objects.create(
            company=self.company,
            transfer_date=self.today,
            from_branch=self.branch,
            to_branch=self.branch,
            from_warehouse=self.warehouse_a,
            to_warehouse=self.warehouse_b,
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("4"))
        post_stock_transfer(transfer, created_by=self.user)
        self.assertEqual(
            Stock.objects.get(branch=self.branch, product=self.product, warehouse=self.warehouse_a).quantity,
            Decimal("6"),
        )
        self.assertEqual(
            Stock.objects.get(branch=self.branch, product=self.product, warehouse=self.warehouse_b).quantity,
            Decimal("4"),
        )
        self._assert_three_way("500", "التحويل بين المخازن")

        # 3) جرد: الدفتري 10 والمعدود 9 → عجز وحدة
        session = StockCountSession.objects.create(company=self.company, branch=self.branch, count_date=self.today)
        line = StockCountLine.objects.create(session=session, product=self.product)
        start_count_session(session, created_by=self.user)
        save_counted_quantities(session, counts=[{"line_id": line.pk, "counted_quantity": "9"}], user=self.user)
        submit_count_session(session, created_by=self.user)
        approve_count_session(session, created_by=self.user, reason="عجز جرد")
        session.refresh_from_db()
        self.assertEqual(session.status, StockCountSession.Status.APPROVED)
        self._assert_three_way("450", "اعتماد الجرد")

        # 4) تسوية مخزون: نقص وحدة أخرى
        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            adjustment_date=self.today,
            kind="DECREASE",
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("5"),
            counted_quantity=Decimal("4"),
        )
        post_stock_adjustment(adjustment, created_by=self.user, warehouse=self.warehouse_a)
        self._assert_three_way("400", "تسوية المخزون")

        # 5) بيع وحدتين: تكلفة البضاعة المباعة 100 من 1200
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=sale,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(sale, created_by=self.user)
        self._assert_three_way("300", "البيع وتكلفة البضاعة المباعة")
        self.assertEqual(self._gl_1200(), Decimal("300.00"))
