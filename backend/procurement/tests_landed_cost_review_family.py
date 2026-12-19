"""عائلة التكلفة المحملة والتقييم — بنود مراجعة ١٨/١٢/٢٠٢٦.

- [عالي] مستند تكلفة محملة بفرع مختلف عن الفاتورة كان يذهب كله إلى ٥٠٠٠.
- [عالي] قيد التكلفة المحملة كان على ١٢٠٠ الثابت لا حساب مخزون الصنف.
- [متوسط] فصل طبقة FIFO عند تكلفة محملة جزئية كان يفقد التشغيلة وتاريخ الاستلام.
- [متوسط] تاريخ مستند قبل تاريخ الفاتورة مقبول.
- [منخفض] بنود تكلفة سالبة مقبولة ما دام الصافي موجبًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from core.models import Branch
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost
from procurement.tests import make_company
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from retail.models import Product, ProductBatch, StockCostLayer
from warehouses.models import Warehouse


class LandedCostReviewFamilyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-F", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _product(self, sku, method="FIFO", tracking=None, **extra):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tracking_mode=tracking or Product.TrackingMode.NONE,
            **extra,
        )

    def _receipt_invoice(self, product, *, received="5", invoiced="5", unit="100", receipt_date=None, batch_number=""):
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-F{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            quantity=Decimal(received),
            unit_cost=Decimal(unit),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh,
            number=f"GRN-F{self.seq}",
            receipt_date=receipt_date or self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(received),
            unit_cost=Decimal(unit),
            batch_number=batch_number,
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-F{self.seq}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal(invoiced),
            unit_cost=Decimal(unit),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, grl

    def _document(self, invoice, *, amount="50", branch=None, document_date=None, lines=None):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=branch or self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-F{self.seq}",
            document_date=document_date or self.today,
            total_amount=Decimal(amount),
        )
        for line_amount in lines if lines is not None else [amount]:
            LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(line_amount))
        return doc

    def test_document_in_another_branch_is_rejected(self):
        """[عالي] فرع مختلف: رفض صريح بدل تحميل التكلفة كلها على ٥٠٠٠."""
        product = self._product("LF-1")
        invoice, _grl = self._receipt_invoice(product)
        other = Branch.objects.create(company=self.company, name="فرع آخر", is_main=False)
        doc = self._document(invoice, branch=other)
        with self.assertRaisesMessage(ValueError, "يختلف عن فرع فاتورة الشراء"):
            post_landed_cost(doc, user=self.user)

    def test_inventory_goes_to_the_product_inventory_account(self):
        """[عالي] الحساب من محلّل الصنف لا ١٢٠٠ الثابت."""
        from accounting.models import ChartOfAccount

        custom = ChartOfAccount.objects.create(
            company=self.company, code="1205", name_ar="مخزون فئة خاصة", kind=ChartOfAccount.Kind.ASSET
        )
        product = self._product("LF-2", inventory_account=custom)
        invoice, _grl = self._receipt_invoice(product)
        doc = self._document(invoice, amount="50")
        post_landed_cost(doc, user=self.user)
        rows = {
            line.account.code: line.debit
            for line in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
        }
        self.assertEqual(rows.get("1205"), Decimal("50.00"))
        self.assertNotIn("1200", rows)

    def test_layer_split_keeps_batch_and_received_date(self):
        """[متوسط] الطبقة المفصولة تحمل التشغيلة وتاريخ الاستلام."""
        receipt_date = self.today - datetime.timedelta(days=10)
        product = self._product("LF-3", tracking=Product.TrackingMode.BATCH)
        invoice, grl = self._receipt_invoice(
            product, received="10", invoiced="5", receipt_date=receipt_date, batch_number="LOT-F"
        )
        doc = self._document(invoice, amount="50")
        post_landed_cost(doc, user=self.user)
        split = StockCostLayer.objects.filter(
            company=self.company, product=product, source_type="goods_receipt_line", source_id=str(grl.pk)
        ).order_by("-unit_cost")
        self.assertEqual(split.count(), 2)
        raised = split.first()
        self.assertEqual(raised.quantity, Decimal("5"))
        self.assertEqual(raised.unit_cost, Decimal("110.0000"))
        self.assertIsNotNone(raised.batch_id, "الطبقة المفصولة فقدت التشغيلة")
        self.assertEqual(raised.batch.batch_number, "LOT-F")
        self.assertEqual(raised.received_date, receipt_date)

    def test_document_date_before_invoice_date_is_rejected(self):
        """[متوسط] تكلفة بتاريخ قبل الفاتورة تضخّم مخزون فترة سابقة."""
        product = self._product("LF-4")
        invoice, _grl = self._receipt_invoice(product)
        doc = self._document(invoice, document_date=self.today - datetime.timedelta(days=3))
        with self.assertRaisesMessage(ValueError, "قبل تاريخ فاتورة الشراء"):
            post_landed_cost(doc, user=self.user)

    def test_negative_cost_line_is_rejected(self):
        """[منخفض] بند سالب داخل مستند تكلفة مرفوض ولو الصافي موجب."""
        product = self._product("LF-5")
        invoice, _grl = self._receipt_invoice(product)
        doc = self._document(invoice, amount="50", lines=["100", "-50"])
        with self.assertRaisesMessage(ValueError, "سالب"):
            post_landed_cost(doc, user=self.user)

    def test_batch_row_is_not_left_untouched_by_split(self):
        """حماية: الفصل لا يغيّر رصيد تشغيلة الاستلام نفسه."""
        product = self._product("LF-6", tracking=Product.TrackingMode.BATCH)
        invoice, _grl = self._receipt_invoice(product, received="10", invoiced="5", batch_number="LOT-G")
        doc = self._document(invoice, amount="50")
        post_landed_cost(doc, user=self.user)
        batch = ProductBatch.objects.get(company=self.company, product=product, batch_number="LOT-G")
        self.assertEqual(batch.quantity, Decimal("10"))
