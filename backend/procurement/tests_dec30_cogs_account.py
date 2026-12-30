"""٣٠ ديسمبر — نصيب تكلفة البضاعة المباعة في التكلفة المحملة على حساب الصنف.

العيب (تقرير مراجعة ٢٩/١٢، الصف ١١): `procurement.services.post_landed_cost`
كان يوزّع نصيب المخزون على حسابات الأصناف (صُحّح في ٢٨/١٢) لكن نصيب
**المصروف/المباع** كان يُقيَّد على ٥٠٠٠ المحفور مهما كان حساب تكلفة الصنف:
صنف له حساب تكلفة مخصص (أو فئة لها حساب) يذهب نصيبه من التكلفة الإضافية
إلى الجذر — فتظهر تكلفة الصنف المخصص أقل وتكلفة ٥٠٠٠ أعلى بالفرق نفسه.

القاعدة: حساب تكلفة الصنف (منتج ← فئة ← ٥٠٠٠) عبر `ProductAccountResolver`،
وباقي تصحيح التقريب على أكبر نصيب صنف لا على حساب الجذر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalLine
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
from retail.costing import consume_stock
from retail.models import Product
from warehouses.models import Warehouse


class LandedCostCogsAccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-C", name="مخزن", is_default=True
        )
        cls.seq = 0

    def _product(self, sku, **extra):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.NONE,
            **extra,
        )

    def _receipt_invoice(self, product, *, quantity="5", unit="100"):
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-C{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh,
            number=f"GRN-C{self.seq}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(quantity),
            unit_cost=Decimal(unit),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-C{self.seq}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _document(self, invoice, amount="50"):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-C{self.seq}",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return doc

    def _consume(self, product, quantity):
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            source_type="test",
            source_id=f"sale-{product.sku}",
        )

    def _rows(self, doc):
        return {
            line.account.code: line.debit
            for line in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
        }

    def test_sold_portion_goes_to_the_product_cogs_account(self):
        """استُلم ٥ وبيع ٢: من ٥٠ تكلفة إضافية، ٣٠ للمخزون و٢٠ لتكلفة الصنف."""
        custom_cogs = ChartOfAccount.objects.create(
            company=self.company, code="5005", name_ar="تكلفة أصناف مخصصة", kind=ChartOfAccount.Kind.EXPENSE
        )
        product = self._product("LF-COGS", cogs_account=custom_cogs)
        invoice = self._receipt_invoice(product)
        self._consume(product, "2")
        doc = self._document(invoice, amount="50")

        post_landed_cost(doc, user=self.user)

        rows = self._rows(doc)
        self.assertEqual(rows.get("5005"), Decimal("20.00"))
        self.assertNotIn("5000", rows)

    def test_sold_portion_without_product_mapping_keeps_5000(self):
        product = self._product("LF-COGS-PLAIN")
        invoice = self._receipt_invoice(product)
        self._consume(product, "2")
        doc = self._document(invoice, amount="50")

        post_landed_cost(doc, user=self.user)

        rows = self._rows(doc)
        self.assertEqual(rows.get("5000"), Decimal("20.00"))

    def test_entry_stays_balanced_with_the_product_cogs_account(self):
        custom_cogs = ChartOfAccount.objects.create(
            company=self.company, code="5006", name_ar="تكلفة أصناف مخصصة ٢", kind=ChartOfAccount.Kind.EXPENSE
        )
        product = self._product("LF-COGS-BAL", cogs_account=custom_cogs)
        invoice = self._receipt_invoice(product)
        self._consume(product, "1")
        doc = self._document(invoice, amount="33.33")

        post_landed_cost(doc, user=self.user)

        lines = JournalLine.objects.filter(entry=doc.journal_entry)
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")),
            sum((line.credit for line in lines), Decimal("0")),
        )
        self.assertEqual(self._rows(doc).get("5006") is not None, True)
