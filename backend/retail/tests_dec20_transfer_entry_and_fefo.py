"""تثبيت سلوك بنود المخزون المفتوحة ١٨ و٢٥ على الكود الحالي.

- ١٨: تحويل المخزون كان يُرحّل قيدًا لكل بند (نفس source_id)، فتصير
  للمستند عدة قيود ويصطدم العكس بـMultipleObjectsReturned. المطلوب قيد
  ١٢٠٠ واحد مجمّع لكل تحويل.
- ٢٥: FEFO كان يقرأ بتاريخ اليوم لا بتاريخ المستند، والبيع لا يخصّص
  تشغيلة. المطلوب أن يختار البيع تشغيلة سارية بتاريخ الفاتورة نفسها.

التستات تُثبت السلوك الصحيح على الكود الحالي (لو رجع العيب تفشل).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from core.models import Branch
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, ProductBatch, SalesInvoice, SalesInvoiceLine, StockTransfer, StockTransferLine
from retail.services import post_sales_invoice, post_stock_transfer
from retail.tests import make_company
from retail.tracking import pick_batch_fefo
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer


class TransferSingleJournalEntryTests(TestCase):
    """بند ١٨: قيد واحد لكل تحويل ولو تعددت بنوده."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.wh1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="T1", name="مخزن أ", is_default=True
        )
        # تحويل بين فرعين: داخل الفرع نفسه لا قيد (النقل بين مخزنين فقط).
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع الوجهة", is_main=False)
        cls.wh2 = Warehouse.objects.create(company=cls.company, branch=cls.branch2, code="T2", name="مخزن ب")
        cls.products = [
            Product.objects.create(
                company=cls.company,
                name=f"صنف تحويل {index}",
                sku=f"TRF-{index}",
                purchase_price=Decimal("50"),
                sale_price=Decimal("90"),
                cost_method="FIFO",
                tax_rate=Decimal("0"),
            )
            for index in (1, 2)
        ]

    def test_two_line_transfer_posts_one_journal_entry(self):
        for product in self.products:
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("50"),
                warehouse=self.wh1,
                movement_date=self.today,
            )
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            transfer_date=self.today,
            from_warehouse=self.wh1,
            to_warehouse=self.wh2,
        )
        for product in self.products:
            StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("5"))

        post_stock_transfer(transfer, created_by=self.user)

        entries = JournalEntry.objects.filter(
            company=self.company, source_type="stock_transfer", source_id=transfer.number
        )
        self.assertEqual(entries.count(), 1, "التحويل لازم يبقى له قيد واحد مجمّع لا قيد لكل بند")
        # القيد يجمع البندين: ٢ × (٥ × ٥٠) = ٥٠٠ على 1200.
        entry = entries.get()
        inventory_lines = [line for line in entry.lines.all() if line.account.code == "1200"]
        self.assertEqual(sum((line.debit for line in inventory_lines), Decimal("0")), Decimal("500.00"))


class SaleBatchFefoTests(TestCase):
    """بند ٢٥: FEFO بتاريخ المستند، والبيع يخصّص التشغيلة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.today = datetime.date.today()
        cls.past = cls.today - datetime.timedelta(days=300)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BT", name="مخزن تشغيلات", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بتشغيلة",
            sku="BATCH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def setUp(self):
        self.product.refresh_from_db()

    def _batch(self, number, expiry, quantity):
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=number,
            expiry_date=expiry,
            quantity=Decimal(quantity),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("50"),
            warehouse=self.warehouse,
            batch=batch,
            movement_date=self.past,
        )
        return batch

    def test_fefo_reads_the_document_date_not_today(self):
        # تشغيلة تنتهي قريبًا (كانت سارية في تاريخ المستند الماضي، ومنتهية اليوم)
        # وأخرى تنتهي بعد سنة.
        soon = self._batch("SOON", self.today - datetime.timedelta(days=200), "5")
        later = self._batch("LATER", self.today + datetime.timedelta(days=365), "5")

        # بتاريخ المستند الماضي: التشغيلة «SOON» كانت سارية وتُختار أولًا.
        self.assertEqual(
            pick_batch_fefo(
                company=self.company, branch=self.branch, product=self.product, quantity=Decimal("3"), on_date=self.past
            ),
            soon,
        )
        # بتاريخ اليوم: «SOON» منتهية فتُختار «LATER».
        self.assertEqual(
            pick_batch_fefo(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("3")),
            later,
        )

    def test_sale_assigns_batch_valid_at_invoice_date(self):
        soon = self._batch("SOON2", self.today - datetime.timedelta(days=200), "5")
        self._batch("LATER2", self.today + datetime.timedelta(days=365), "5")

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.past,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("3"),
            unit_price=Decimal("90"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)

        line.refresh_from_db()
        self.assertEqual(line.batch_id, soon.pk, "البيع لازم يخصّص التشغيلة السارية بتاريخ الفاتورة")


class WarehouseTransferSingleJournalEntryTests(TestCase):
    """بند ١٨ (مستند تحويل المخازن): قيد واحد مجمّع لكل التحويل."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع مخازن", is_main=False)
        cls.source = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="W-SRC", name="مصدر")
        cls.dest = Warehouse.objects.create(company=cls.company, branch=cls.branch2, code="W-DST", name="وجهة")
        cls.products = [
            Product.objects.create(
                company=cls.company,
                name=f"صنف مخزن {index}",
                sku=f"WT-{index}",
                purchase_price=Decimal("40"),
                sale_price=Decimal("70"),
                cost_method="FIFO",
                tax_rate=Decimal("0"),
            )
            for index in (1, 2)
        ]

    def test_two_line_warehouse_transfer_posts_one_journal_entry(self):
        for product in self.products:
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("40"),
                warehouse=self.source,
                movement_date=self.today,
            )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.source,
            to_warehouse=self.dest,
            number="WT-ENTRY-1",
            transfer_date=self.today,
            created_by=self.user,
        )
        for product in self.products:
            WarehouseTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal("5"))

        post_warehouse_transfer(transfer, created_by=self.user)

        entries = JournalEntry.objects.filter(
            company=self.company, source_type="warehouse_transfer", source_id=transfer.number
        )
        self.assertEqual(entries.count(), 1, "شحن التحويل لازم يبقى له قيد واحد مجمّع لا قيد لكل بند")
        entry = entries.get()
        inventory_lines = [line for line in entry.lines.all() if line.account.code == "1200"]
        self.assertEqual(sum((line.debit for line in inventory_lines), Decimal("0")), Decimal("400.00"))
