"""عكس فاتورة الشراء: حركة المخزون بتاريخ العكس لا بتاريخ اليوم.

العيب: `reverse_purchase_invoice` تستقبل `entry_date` لعكس القيد، لكن سحب
المخزون يمرّر `movement_date=clock_today()` — فتقع حركة المخزون في فترة والقيد
في فترة أخرى: قيمة المخزون الدفتري لا تساوي رصيد 1200 في نهاية الفترة، وتكلفة
الصرف تظهر في شهر غير شهر قيد العكس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, StockMovement
from warehouses.models import Warehouse


class PurchaseReversalDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.invoice_date = datetime.date(2026, 1, 10)
        cls.reversal_date = datetime.date(2026, 2, 15)
        create_fiscal_year(cls.company, 2026)
        Warehouse.objects.create(
            company=cls.company,
            branch=cls.branch,
            code="WH-REV-DATE",
            name="مخزن عكس الفاتورة",
            is_default=True,
        )
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد تاريخ العكس", opening_balance=0)

    def test_stock_reversal_uses_the_reversal_date(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف عكس شراء",
            sku="PUR-REV-DATE",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-REV-DATE-1",
            invoice_date=self.invoice_date,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

        reverse_purchase_invoice(invoice, user=self.user, entry_date=self.reversal_date)

        movement = (
            StockMovement.objects.filter(
                company=self.company,
                source_type="purchase_invoice_line",
                source_id=str(line.pk),
            )
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(movement, "لم تُسجَّل حركة سحب المخزون لعكس الفاتورة")
        self.assertEqual(movement.movement_date, self.reversal_date)
        invoice.refresh_from_db()
        self.assertEqual(invoice.reversal_entry.entry_date, self.reversal_date)
