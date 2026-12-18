"""خصم المورد على فاتورة الشراء: خصم بند وخصم مستند.

الخصم كان يُدفن في تكلفة الوحدة (لا حقل له)، فيضيع أثره من التدقيق
وتُحسب الضريبة على أساس أعلى من الحقيقي. القاعدة هنا نفس البيع:
خصم البند يُطرح من قيمة البند، وخصم المستند يوزَّع على البنود بنسبتها،
والضريبة على صافي كل بند بعد حصته، وتكلفة المخزون بالصافي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    post_purchase_invoice,
    post_purchase_return,
    reverse_purchase_invoice,
    reverse_purchase_return,
)
from purchasing.tests import make_company
from retail.models import Product, Stock, StockCostLayer


class PurchaseDiscountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        self.supplier.refresh_from_db()

    def _product(self, sku, method="FIFO"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
            tax_rate=Decimal("0"),
        )

    def _invoice(self, number, rows, *, discount="0", tax_rate="0"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
            discount_total=Decimal(discount),
        )
        lines = []
        for product, qty, unit_cost, line_discount in rows:
            lines.append(
                PurchaseInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal(qty),
                    unit_cost=Decimal(unit_cost),
                    discount_amount=Decimal(line_discount),
                    tax_rate=Decimal(tax_rate),
                )
            )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice, lines

    def _journal(self, entry):
        rows = {}
        for line in JournalLine.objects.filter(entry=entry).select_related("account"):
            rows[line.account.code] = (line.debit, line.credit)
        return rows

    def _stock_value(self, product):
        return sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=product)),
            Decimal("0"),
        )

    def test_document_discount_reduces_inventory_and_payable(self):
        product = self._product("DISC-1")
        invoice, _lines = self._invoice("PI-D1", [(product, "10", "50", "0")], discount="100")

        self.assertEqual(invoice.subtotal, Decimal("500.00"))
        self.assertEqual(invoice.discount_total, Decimal("100.00"))
        self.assertEqual(invoice.total, Decimal("400.00"))
        rows = self._journal(invoice.journal_entry)
        self.assertEqual(rows["1200"], (Decimal("400.00"), Decimal("0.00")))
        self.assertEqual(rows["2000"], (Decimal("0.00"), Decimal("400.00")))
        # المخزون دخل بالصافي: 10 × 40.
        self.assertEqual(self._stock_value(product), Decimal("400.00"))
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_document_discount_reduces_tax_base(self):
        product = self._product("DISC-2")
        invoice, _lines = self._invoice("PI-D2", [(product, "10", "50", "0")], discount="100", tax_rate="10")

        # أساس الضريبة 400 لا 500: ضريبة 40 لا 50.
        self.assertEqual(invoice.subtotal, Decimal("500.00"))
        self.assertEqual(invoice.tax_total, Decimal("40.00"))
        self.assertEqual(invoice.total, Decimal("440.00"))
        rows = self._journal(invoice.journal_entry)
        self.assertEqual(rows["2100"], (Decimal("40.00"), Decimal("0.00")))
        self.assertEqual(rows["2000"], (Decimal("0.00"), Decimal("440.00")))
        self.assertEqual(rows["1200"], (Decimal("400.00"), Decimal("0.00")))

    def test_line_discount_reduces_line_value(self):
        product = self._product("DISC-3")
        invoice, lines = self._invoice("PI-D3", [(product, "10", "50", "50")])

        self.assertEqual(lines[0].line_total, Decimal("450.00"))
        self.assertEqual(invoice.subtotal, Decimal("450.00"))
        self.assertEqual(invoice.total, Decimal("450.00"))
        self.assertEqual(self._stock_value(product), Decimal("450.00"))

    def test_document_discount_split_between_two_lines(self):
        first = self._product("DISC-4A")
        second = self._product("DISC-4B")
        invoice, _lines = self._invoice("PI-D4", [(first, "10", "50", "0"), (second, "10", "50", "0")], discount="100")
        # 100 على بندين متساويين: 50 لكل بند، وتكلفة كل صنف 450.
        self.assertEqual(invoice.total, Decimal("900.00"))
        self.assertEqual(self._stock_value(first), Decimal("450.00"))
        self.assertEqual(self._stock_value(second), Decimal("450.00"))

    def test_return_of_discounted_invoice_takes_its_discount_share(self):
        product = self._product("DISC-5")
        invoice, lines = self._invoice("PI-D5", [(product, "10", "50", "0")], discount="100")
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-D5",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=lines[0],
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()

        # نصيب 4 وحدات من خصم 100 = 40، فالمردود للمورّد 200−40 = 160،
        # والمخزون يخرج بتكلفته الصافية 4×40 = 160.
        self.assertEqual(pr.total, Decimal("160.00"))
        rows = self._journal(pr.journal_entry)
        self.assertEqual(rows["2000"], (Decimal("160.00"), Decimal("0.00")))
        self.assertEqual(rows["1200"], (Decimal("0.00"), Decimal("160.00")))
        self.assertEqual(self._stock_value(product), Decimal("240.00"))

        # عكس المرتجع يعيد الحالة كما كانت.
        reverse_purchase_return(pr, user=self.user)
        self.assertEqual(self._stock_value(product), Decimal("400.00"))

    def test_reverse_discounted_invoice_clears_inventory(self):
        product = self._product("DISC-6")
        invoice, _lines = self._invoice("PI-D6", [(product, "10", "50", "0")], discount="100")
        reverse_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(self._stock_value(product), Decimal("0"))
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("0"))

    def test_discount_cannot_exceed_subtotal(self):
        product = self._product("DISC-7")
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-D7",
            invoice_date=self.today,
            discount_total=Decimal("600"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("10"), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        with self.assertRaises(ValueError) as ctx:
            post_purchase_invoice(invoice, user=self.user)
        self.assertIn("أكبر من إجمالي البنود", str(ctx.exception))

    def _entry_balanced(self, entry):
        rows = list(JournalLine.objects.filter(entry=entry))
        return sum((r.debit for r in rows), Decimal("0")) == sum((r.credit for r in rows), Decimal("0"))

    def test_full_cycle_discount_partial_return_and_reversals_balance(self):
        """دورة كاملة: فاتورة بخصم وضريبة → مرتجع جزئي → عكسه → عكس الفاتورة.

        كل قيد متوازن، والذمة تعود صفرًا، والمخزون صفرًا — دليل محاسبي
        صناعي على أن الخصم ونصيبه في المرتجع لا يتركان فرقًا معلقًا.
        """
        product = self._product("DISC-CYCLE")
        invoice, lines = self._invoice("PI-CYCLE", [(product, "10", "50", "0")], discount="100", tax_rate="10")
        self.assertTrue(self._entry_balanced(invoice.journal_entry))
        self.assertEqual(invoice.total, Decimal("440.00"))

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-CYCLE",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=lines[0],
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("10"),
        )
        post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertTrue(self._entry_balanced(pr.journal_entry))
        # 4 وحدات: صافي 160 (بعد نصيب الخصم 40) + ضريبة 16 = 176.
        self.assertEqual(pr.total, Decimal("176.00"))
        self.assertEqual(self._stock_value(product), Decimal("240.00"))

        reverse_purchase_return(pr, user=self.user)
        self.assertEqual(self._stock_value(product), Decimal("400.00"))

        reverse_purchase_invoice(invoice, user=self.user)
        self.assertEqual(self._stock_value(product), Decimal("0"))
        # 2000 عبر الشركة كلها صفر: لا ذمة معلقة بعد العكس.
        net_2000 = sum(
            (
                line.debit - line.credit
                for line in JournalLine.objects.filter(entry__company=self.company, account__code="2000")
            ),
            Decimal("0"),
        )
        self.assertEqual(net_2000, Decimal("0"))
