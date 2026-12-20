"""سيناريو بند ٩ (مش متأكد): مستند تسوية خصم منبع مبكر يقفل الشهر.

السؤال: لو المستند اتعمل على لقطة ناقصة (مرتجع وحده −١٠٠)، هل الفاتورة
اللي بتيجي بعده في نفس الشهر بتترفض للأبد؟
السيناريو: مرتجع −١٠٠ في الشهر ← مستند ← فاتورة بخصم ١٠٠٠ في نفس الشهر
← محاولة مستند تاني، ثم حذف المستند غير المسدد وإعادة الإنشاء.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from tax.models import WhtSettlement
from tax.services import create_wht_settlement
from tax.tests import make_company
from treasury.models import TreasuryAccount


class Item9ScenarioTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.start = self.today.replace(day=1)
        self.end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="WHT-9",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    def _post_invoice(self, wht_rate="3", number="PI-9"):
        supplier = create_supplier_with_opening(company=self.company, name=f"مورّد {number}", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=number,
            invoice_date=self.today,
            wht_rate=Decimal(wht_rate),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def test_early_document_blocks_then_delete_and_recreate_works(self):
        # مستند مبكر على لقطة فيها خصم ضئيل فقط (١٠٠٠ × ٣٪ = ٣٠).
        self._post_invoice(number="PI-9-A")
        first = create_wht_settlement(self.company, self.start, self.end, user=self.user)
        self.assertEqual(first.total_withheld, Decimal("30.00"))
        # فاتورة تانية بنفس الشهر بعد إنشاء المستند.
        self._post_invoice(wht_rate="5", number="PI-9-B")
        with self.assertRaisesMessage(ValueError, "تتداخل مع مستند قائم"):
            create_wht_settlement(self.company, self.start, self.end, user=self.user)
        # المستند غير المسدد يُحذف (مسار الشاشة) ثم يُنشأ من جديد باللقطة الكاملة.
        first.delete()
        rebuilt = create_wht_settlement(self.company, self.start, self.end, user=self.user)
        self.assertEqual(rebuilt.total_withheld, Decimal("80.00"))
        self.assertEqual(WhtSettlement.objects.filter(company=self.company).count(), 1)
