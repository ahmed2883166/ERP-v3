"""٢٥ ديسمبر — خصم المورّد + ضريبة غير قابلة للاسترداد في نفس الفاتورة،
ثم مرتجع جزئي.

الفجوة (تقرير مراجع خارجي ٢٥/١٢، مُتحقَّق منها بالتشغيل):
`compute_totals` يحسب الضريبة على الصافي **بعد** خصم المورّد، لكن
`split_tax_totals` و`line_non_recoverable_tax` كانتا تحسبانها على
الصافي **قبل** الخصم. النتيجة على فاتورة مخصومة فيها ضريبة غير قابلة:

- الضريبة غير القابلة المرسملة على المخزون أكبر من ضريبتها الحقيقية،
  و٢١٠٠ ياخد رصيدًا دائنًا (مدين سالب) بمقدار الفرق بلا مبرر؛
- القيد يظل متوازنًا (لأن ٢١٠٠ يُحسب كباقي ضريبة الفاتورة)، فالعيب
  لا يظهر كاختلال توازن بل كتصنيف خاطئ بين ١٢٠٠ و٢١٠٠؛
- المرتجع الجزئي يوزّع غير القابلة بنسبة مختلفة عن الفاتورة (يضربها في
  نسبة الخصم مرة ثانية)، فينشأ فرق بين تكلفة المخزون الخارجة والضريبة
  المعكوسة، وقد يرفض post_journal المرتجع لعدم التوازن.

السيناريو هنا: فاتورة مباشرة (بلا إذن استلام) ببند ضريبة جدول ٥٪ غير
قابلة للاسترداد، وخصم مورّد على المستند، ثم مرتجع نصف الكمية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import (
    apply_invoice_currency_totals,
    line_non_recoverable_tax,
    post_purchase_invoice,
    post_purchase_return,
    split_tax_totals,
)
from purchasing.tests import make_company
from retail.models import Product, StockCostLayer
from tax.services import seed_tax_codes


def gl(company, code):
    """رصيد حساب (مدين - دائن) من القيود الفعّالة."""
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


def entry_of(company, source_type, source_id):
    return JournalEntry.objects.get(company=company, source_type=source_type, source_id=str(source_id))


def entry_balance(entry):
    return sum((line.debit - line.credit for line in entry.lines.all()), Decimal("0"))


def entry_by_account(entry):
    return {line.account.code: (line.debit - line.credit) for line in entry.lines.select_related("account").all()}


class DiscountPlusNonRecoverableTaxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد خصم وضريبة", opening_balance=0)
        codes = {code.code: code for code in seed_tax_codes(cls.company)}
        cls.nonrec = codes["VAT-5-SCHEDULE"]  # ٥٪ غير قابلة للاسترداد
        cls.recoverable = codes["VAT-14"]  # ١٤٪ قابلة للاسترداد
        cls.product = Product.objects.create(
            company=cls.company,
            sku="D25-DISC-NONREC",
            name="صنف خصم وضريبة غير قابلة",
            cost_method="FIFO",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
        )
        cls.product2 = Product.objects.create(
            company=cls.company,
            sku="D25-DISC-REC",
            name="صنف خصم وضريبة قابلة",
            cost_method="FIFO",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
        )

    def _invoice(self, discount, lines):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PI-D25-{discount}-{len(lines)}",
            invoice_date=self.today,
            discount_amount=discount,
        )
        for product, quantity, unit_cost, rate, code in lines:
            PurchaseInvoiceLine.objects.create(
                invoice=invoice,
                product=product,
                quantity=quantity,
                unit_cost=unit_cost,
                tax_rate=rate,
                tax_code=code,
            )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        return invoice

    def _return(self, invoice, invoice_line, quantity, unit_cost, rate, number):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=number,
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=invoice_line.product,
            invoice_line=invoice_line,
            quantity=quantity,
            unit_cost=unit_cost,
            tax_rate=rate,
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        return pr

    # ------------------------------------------------------------------
    def test_split_uses_the_tax_basis_after_the_supplier_discount(self):
        """١٠×١٠٠ = ١٠٠٠، خصم ١٠٠ ⇒ أساس الضريبة ٩٠٠ ⇒ ٥٪ = ٤٥ (كلها غير قابلة)."""
        invoice = self._invoice(
            Decimal("100"), [(self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec)]
        )
        line = invoice.lines.get()

        self.assertEqual(invoice.subtotal, Decimal("1000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("100.00"))
        self.assertEqual(invoice.tax_total, Decimal("45.00"), "ضريبة الفاتورة على الأساس بعد الخصم")
        self.assertEqual(invoice.total, Decimal("945.00"))

        # الدالتان يجب أن تحسبا على نفس الأساس: ٤٥ لا ٥٠.
        # نفس ما يمرّره الترحيل: خصم المستند بعملة الفاتورة.
        split = split_tax_totals([line], discount=invoice.discount_amount)
        self.assertEqual(split["non_recoverable"], Decimal("45.00"), f"split={split}")
        self.assertEqual(split["recoverable"], Decimal("0.00"), f"split={split}")
        self.assertEqual(line_non_recoverable_tax(line, discount_share=Decimal("100.00")), Decimal("45.00"))

    def test_posting_a_discounted_invoice_with_non_recoverable_tax(self):
        invoice = self._invoice(
            Decimal("100"), [(self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec)]
        )
        post_purchase_invoice(invoice, user=self.user)

        entry = entry_of(self.company, "purchase_invoice", invoice.pk)
        rows = entry_by_account(entry)
        print(
            "INVOICE single-line entry:", {k: str(v) for k, v in sorted(rows.items())}, "balance:", entry_balance(entry)
        )

        self.assertEqual(entry_balance(entry), Decimal("0.00"), f"القيد غير متوازن: {rows}")
        # المخزون = ٩٠٠ صافي بعد الخصم + ٤٥ ضريبة غير قابلة = ٩٤٥.
        self.assertEqual(gl(self.company, "1200"), Decimal("945.00"), f"rows={rows}")
        # لا ضريبة قابلة للاسترداد في هذه الفاتورة: ٢١٠٠ يجب أن يبقى صفرًا.
        self.assertEqual(gl(self.company, "2100"), Decimal("0.00"), f"رصيد ٢١٠٠ غير مبرر — rows={rows}")
        self.assertEqual(gl(self.company, "2000"), Decimal("-945.00"), f"rows={rows}")

        layer = StockCostLayer.objects.get(company=self.company, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("94.5000"), "تكلفة الطبقة = ٩٠ صافي + ٤.٥ ضريبة")

    def test_mixed_invoice_keeps_the_recoverable_tax_on_the_discounted_basis(self):
        """بندان متساويان (غير قابلة ٥٪ + قابلة ١٤٪)، خصم ٢٠٠ على ٢٠٠٠."""
        invoice = self._invoice(
            Decimal("200"),
            [
                (self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec),
                (self.product2, Decimal("10"), Decimal("100"), Decimal("14"), self.recoverable),
            ],
        )
        post_purchase_invoice(invoice, user=self.user)

        entry = entry_of(self.company, "purchase_invoice", invoice.pk)
        rows = entry_by_account(entry)
        print("INVOICE mixed entry:", {k: str(v) for k, v in sorted(rows.items())}, "balance:", entry_balance(entry))

        # أساس كل بند بعد الخصم ٩٠٠ ⇒ ٤٥ غير قابلة + ١٢٦ قابلة = ١٧١.
        self.assertEqual(invoice.tax_total, Decimal("171.00"))
        self.assertEqual(entry_balance(entry), Decimal("0.00"), f"rows={rows}")
        self.assertEqual(gl(self.company, "2100"), Decimal("126.00"), f"rows={rows}")
        self.assertEqual(gl(self.company, "1200"), Decimal("1845.00"), f"rows={rows}")  # ٩٠٠+٤٥ + ٩٠٠
        self.assertEqual(gl(self.company, "2000"), Decimal("-1971.00"), f"rows={rows}")

    def test_partial_return_of_a_discounted_non_recoverable_invoice(self):
        """مرتجع ٥ من ١٠: نصيب الوحدة من الخصم والضريبة غير القابلة زي الفاتورة."""
        invoice = self._invoice(
            Decimal("100"), [(self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec)]
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice_line = invoice.lines.get()
        before = {"1200": gl(self.company, "1200"), "2100": gl(self.company, "2100")}

        pr = self._return(invoice, invoice_line, Decimal("5"), Decimal("100"), Decimal("5"), "PR-D25-NONREC")
        entry = pr.journal_entry
        rows = entry_by_account(entry)
        print("RETURN entry:", {k: str(v) for k, v in sorted(rows.items())}, "balance:", entry_balance(entry))
        print("RETURN totals:", pr.subtotal, pr.tax_total, pr.total)

        self.assertEqual(entry_balance(entry), Decimal("0.00"), f"قيد المرتجع غير متوازن: {rows}")
        # نصف الفاتورة: صافي ٤٥٠ + ضريبة ٢٢.٥ ⇒ ٤٧٢.٥ تخرج من المخزون.
        self.assertEqual(pr.subtotal, Decimal("500.00"))
        self.assertEqual(pr.tax_total, Decimal("22.50"))
        self.assertEqual(pr.total, Decimal("472.50"))
        self.assertEqual(gl(self.company, "1200"), before["1200"] - Decimal("472.50"), f"rows={rows}")
        self.assertEqual(gl(self.company, "2100"), Decimal("0.00"), f"rows={rows}")
        self.assertEqual(gl(self.company, "2000"), Decimal("-472.50"), f"rows={rows}")

    def test_partial_return_on_a_mixed_discounted_invoice(self):
        """فاتورة مختلطة تُرحَّل، ثم مرتجع نصف بند الضريبة غير القابلة."""
        invoice = self._invoice(
            Decimal("200"),
            [
                (self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec),
                (self.product2, Decimal("10"), Decimal("100"), Decimal("14"), self.recoverable),
            ],
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice_line = invoice.lines.get(product=self.product)
        before = {"1200": gl(self.company, "1200"), "2100": gl(self.company, "2100")}

        pr = self._return(invoice, invoice_line, Decimal("5"), Decimal("100"), Decimal("5"), "PR-D25-MIX")
        entry = pr.journal_entry
        rows = entry_by_account(entry)
        print("RETURN mixed entry:", {k: str(v) for k, v in sorted(rows.items())}, "balance:", entry_balance(entry))

        self.assertEqual(entry_balance(entry), Decimal("0.00"), f"قيد المرتجع غير متوازن: {rows}")
        # نصف بند الضريبة غير القابلة: ٤٥٠ صافي + ٢٢.٥ ضريبة = ٤٧٢.٥ من المخزون.
        self.assertEqual(gl(self.company, "1200"), before["1200"] - Decimal("472.50"), f"rows={rows}")
        self.assertEqual(gl(self.company, "2100"), before["2100"], f"rows={rows}")

    def test_discounted_invoice_on_a_goods_receipt_stays_balanced(self):
        """فاتورة إذن استلام بخصم + ضريبة غير قابلة: القيد لازم يتوازن.

        مسار الإذن يستلم المخزون بتكلفة الإذن قبل الفاتورة، فخصم المورّد
        يجب أن يظهر كفرق سعر (5100) لا أن يسقط من القيد.
        """
        from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseOrder, PurchaseOrderLine
        from purchasing.services import post_goods_receipt

        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-D25-GRN",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-D25",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-D25-GRN",
            invoice_date=self.today,
            goods_receipt=grn,
            purchase_order=order,
            discount_amount=Decimal("100"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.nonrec,
            goods_receipt_line=grl,
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)

        entry = entry_of(self.company, "purchase_invoice", invoice.pk)
        rows = entry_by_account(entry)
        print("INVOICE grn entry:", {k: str(v) for k, v in sorted(rows.items())}, "balance:", entry_balance(entry))
        self.assertEqual(entry_balance(entry), Decimal("0.00"), f"القيد غير متوازن: {rows}")

    def test_vat_report_split_matches_the_posted_2100(self):
        """تقرير ضريبة المشتريات لازم يطابق ٢١٠٠ و١٢٠٠ بعد الخصم."""
        from reports.services import _purchase_tax_split

        invoice = self._invoice(
            Decimal("200"),
            [
                (self.product, Decimal("10"), Decimal("100"), Decimal("5"), self.nonrec),
                (self.product2, Decimal("10"), Decimal("100"), Decimal("14"), self.recoverable),
            ],
        )
        post_purchase_invoice(invoice, user=self.user)
        split = _purchase_tax_split(PurchaseInvoice, self.company, self.today, self.today, "invoice_date")
        self.assertEqual(split["non_recoverable"], Decimal("45.00"), f"split={split}")
        self.assertEqual(split["recoverable"], gl(self.company, "2100"), f"split={split}")
        self.assertEqual(split["recoverable"], Decimal("126.00"), f"split={split}")
