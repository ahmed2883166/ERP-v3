"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 4:
منتج خدمة في فاتورة شراء مباشرة يدخل المخزون (رصيد + طبقة تكلفة + 1200).

الصح: لا مخزون ولا طبقة ولا 1200 لسطر الخدمة؛ تكلفته مصروف مشترى (5300)،
والقيد متوازن، والمورد مستحق بكامل الفاتورة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, Stock, StockCostLayer


class ServiceProductPurchaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.goods = Product.objects.create(
            company=cls.company,
            name="بضاعة",
            sku="G-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.service = Product.objects.create(
            company=cls.company,
            name="خدمة نقل",
            sku="S-1",
            is_service=True,
            purchase_price=Decimal("0"),
            sale_price=Decimal("0"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.goods.refresh_from_db()
        self.service.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice(self, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.goods,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_cost=Decimal("300"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def _gl(self, code):
        return JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, code)
        ).aggregate(net=Sum("debit") - Sum("credit"))["net"] or Decimal("0")

    def test_service_line_does_not_enter_stock(self):
        invoice = self._invoice("PI-SVC")
        post_purchase_invoice(invoice, user=self.user)

        self.assertFalse(Stock.objects.filter(branch=self.branch, product=self.service).exists())
        self.assertFalse(StockCostLayer.objects.filter(product=self.service).exists())
        # البضاعة وحدها في 1200، والخدمة على 5300، والقيد متوازن.
        self.assertEqual(self._gl("1200"), Decimal("500.00"))
        self.assertEqual(self._gl("5300"), Decimal("300.00"))
        self.assertEqual(self._gl("2000"), Decimal("-800.00"))
        entry = invoice.journal_entry
        debit = entry.lines.aggregate(s=Sum("debit"))["s"]
        credit = entry.lines.aggregate(s=Sum("credit"))["s"]
        self.assertEqual(debit, credit)
        self.assertEqual(debit, Decimal("800.00"))
