"""fixes18 B: قيد تحويل الفروع، ذاكرة خريطة السداد، المرتجعات غير المرتبطة."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import reverse_journal
from core.models import Branch
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import purchase_invoice_payment_for, purchase_invoice_payment_map
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, StockTransfer, StockTransferLine
from retail.services import (
    post_stock_transfer,
    sales_invoice_payment_for,
    sales_invoice_payment_map,
    ship_stock_transfer,
)
from retail.tests import make_company


class Fixes18bTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()

    def _gl1200(self, branch):
        agg = JournalLine.objects.filter(
            entry__company=self.company,
            account__code="1200",
            branch=branch,
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _transfer(self, qty, cost, ship=False):
        product = Product.objects.create(
            company=self.company,
            name="صنف تحويل",
            sku=f"TR-{qty}-{cost}-{ship}",
            purchase_price=Decimal(str(cost)),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"fx18b-{product.pk}",
        )
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-FX18B-{product.pk}",
            transfer_date=self.today,
        )
        StockTransferLine.objects.create(transfer=transfer, product=product, quantity=Decimal(str(qty)))
        if ship:
            ship_stock_transfer(transfer, created_by=self.user)
        else:
            post_stock_transfer(transfer, created_by=self.user)
        return transfer

    def test_post_transfer_journal_moves_1200_between_branches(self):
        # 50 وحدة × 40 = 2,000: مدين 1200 فرع الوجهة، دائن فرع المصدر.
        self._transfer(50, 40)
        self.assertEqual(self._gl1200(self.branch2), Decimal("2000.00"))
        self.assertEqual(self._gl1200(self.branch), Decimal("-2000.00"))
        entry = JournalEntry.objects.get(company=self.company, source_type="stock_transfer")
        # عكس القيد يلغي أثر الفرعين معًا.
        reverse_journal(entry, created_by=self.user)
        self.assertEqual(self._gl1200(self.branch2), Decimal("0.00"))
        self.assertEqual(self._gl1200(self.branch), Decimal("0.00"))

    def test_ship_transfer_journal_at_ship(self):
        self._transfer(10, 30, ship=True)
        self.assertEqual(self._gl1200(self.branch2), Decimal("300.00"))
        self.assertEqual(self._gl1200(self.branch), Decimal("-300.00"))

    def _sales_invoice(self, customer, number, total, days_ago=0):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=days_ago),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal(str(total)),
        )

    def test_sales_payment_for_all_siblings_and_unlinked_return(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        inv1 = self._sales_invoice(customer, "INV-1", 1000, days_ago=10)
        inv2 = self._sales_invoice(customer, "INV-2", 2000, days_ago=5)
        # مرتجع غير مرتبط 1,500: يغطي الأولى كاملة و500 من الثانية.
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            sales_invoice=None,
            number="RET-1",
            return_date=self.today,
            status=SalesReturn.Status.POSTED,
            total=Decimal("1500"),
        )
        context = {}
        first = sales_invoice_payment_for(context, inv1)
        second = sales_invoice_payment_for(context, inv2)
        self.assertEqual(first["remaining_amount"], Decimal("0.00"))
        self.assertEqual(second["remaining_amount"], Decimal("1500.00"))
        self.assertEqual(second["payment_status"], "unpaid")
        # مجموع المتبقي = 3,000 − 1,500 مرتجع.
        result = sales_invoice_payment_map(self.company, [inv1, inv2])
        total_remaining = sum((r["remaining_amount"] for r in result.values()), Decimal("0"))
        self.assertEqual(total_remaining, Decimal("1500.00"))

    def test_purchase_payment_for_all_siblings_and_unlinked_return(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        inv1 = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PINV-1",
            invoice_date=self.today - datetime.timedelta(days=10),
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("1000"),
        )
        inv2 = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PINV-2",
            invoice_date=self.today - datetime.timedelta(days=5),
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("2000"),
        )
        PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            purchase_invoice=None,
            number="PRET-1",
            return_date=self.today,
            status=PurchaseReturn.Status.POSTED,
            total=Decimal("1500"),
        )
        context = {}
        first = purchase_invoice_payment_for(context, inv1)
        second = purchase_invoice_payment_for(context, inv2)
        self.assertEqual(first["remaining_amount"], Decimal("0.00"))
        self.assertEqual(second["remaining_amount"], Decimal("1500.00"))
        result = purchase_invoice_payment_map(self.company, [inv1, inv2])
        total_remaining = sum((r["remaining_amount"] for r in result.values()), Decimal("0"))
        self.assertEqual(total_remaining, Decimal("1500.00"))
