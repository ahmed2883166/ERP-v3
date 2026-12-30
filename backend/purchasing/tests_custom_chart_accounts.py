"""شجرة أكواد مخصصة: ضريبة غير قابلة للاسترداد على حساب مخزون الصنف.

السيناريو الذي بدأ المراجعة (٢٩ ديسمبر ٢٠٢٦): صنف مربوط بحساب مخزون مخصص
غير 1200، وفاتورة شراء وصلت بإذن استلام (فلا قيمة مخزون على بنود الفاتورة
نفسها) وضريبتها غير قابلة للاسترداد فتُرسمل على المخزون. قبل الإصلاح كانت
الضريبة تُقيَّد على 1200 المحفور:
  * شركة فيها حساب فرعي تحت 1200 ترفض الفاتورة أصلًا —
    «الحساب 1200 حساب أب له حسابات فرعية؛ رحّل على الحساب الفرعي المناسب»،
  * أو تُقيَّد على 1200 فيبقى رصيد حساب المخزون المخصص أقل من قيمة المخزون
    الفعلية بفرق الضريبة، والقيد متوازن — فيمرّ التست القديم
    (‏tests_nonrec_balance) لأنه يقرأ 1200 وحده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product
from tax.services import seed_tax_codes

CUSTOM_INVENTORY_CODE = "1299"


class CustomInventoryAccountTests(TestCase):
    """شركة بدليل مخصص: حساب مخزون فرعي تحت 1200 لصنف بعينه."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        codes = {code.code: code for code in seed_tax_codes(cls.company)}
        cls.nonrec_code = codes["VAT-5-SCHEDULE"]

        cls.root_inventory = ChartOfAccount.objects.get(company=cls.company, code="1200")
        cls.inventory_account = ChartOfAccount.objects.create(
            company=cls.company,
            code=CUSTOM_INVENTORY_CODE,
            name_ar="مخزون مواد طبية",
            kind=ChartOfAccount.Kind.ASSET,
            parent=cls.root_inventory,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بحساب مخزون مخصص",
            sku="CUSTOM-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode="BATCH",
            inventory_account=cls.inventory_account,
        )

    def setUp(self):
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice_with_receipt(self, product, tax_code, rate, number):
        """أمر شراء ← إذن استلام مرحّل ← فاتورة بلا قيمة مخزون على بنودها."""
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{number}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-{number}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            batch_number=f"B-{number}",
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-{number}",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=rate,
            tax_code=tax_code,
            goods_receipt_line=grl,
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _entry(self, invoice):
        return JournalEntry.objects.get(company=self.company, source_type="purchase_invoice", source_id=str(invoice.pk))

    def _by_account(self, entry, account):
        return sum(
            (line.debit - line.credit for line in entry.lines.all() if line.account_id == account.pk), Decimal("0")
        )

    def test_non_recoverable_tax_capitalised_on_item_inventory_account(self):
        """الضريبة غير القابلة للاسترداد تُرسمل على حساب مخزون الصنف المخصص."""
        invoice = self._invoice_with_receipt(self.product, self.nonrec_code, Decimal("10"), "NONREC-CUSTOM")

        entry = self._entry(invoice)
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit, "القيد غير متوازن")

        # ١٠ × ١٠٠ = ١٠٠٠ قيمة، والضريبة غير القابلة للاسترداد ١٠٪ = ١٠٠ على حساب الصنف.
        self.assertEqual(
            self._by_account(entry, self.inventory_account),
            Decimal("100.00"),
            "رصيد حساب المخزون لا يساوي قيمة المخزون الفعلية",
        )
        self.assertEqual(
            self._by_account(entry, self.root_inventory),
            Decimal("0.00"),
            "الضريبة رُسمِلت على 1200 المحفور لا على حساب الصنف",
        )
