"""بند ٦ من إعادة عد ١٧/١٢ (جزئي): كشف الشريك التاريخي يستبعد الفاتورة المعكوسة.

`ar_aging`/`ap_aging` ومساعدا القيمة الدفترية كانوا يقرأون `POSTED` وحدها،
فالفاتورة التي رُحّلت ثم عُكست لاحقًا تغيب عن كشف تاريخ يسبق العكس مع
أنها كانت قائمة في ذلك التاريخ — فيقلّ رصيد 1100/2000 التاريخي عن
الأستاذ. الصحيح: تظهر حتى تاريخ العكس وتختفي منه فصاعدًا (نفس قاعدة
المرتجعات والإيصالات في الملف نفسه).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from reports.services import ap_aging, ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice, reverse_sales_invoice
from retail.tests import make_company


class HistoricalAgingReversedInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.invoice_date = self.today - datetime.timedelta(days=30)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="P-AG-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="aging-1",
        )

    def _sell_and_reverse(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-AG-1",
            invoice_date=self.invoice_date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        reverse_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _buy_and_reverse(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-AG-1",
            invoice_date=self.invoice_date,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_reversed_sales_invoice_appears_before_its_reversal_date_only(self):
        invoice = self._sell_and_reverse()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        before = ar_aging(self.company, self.today - datetime.timedelta(days=1))
        self.assertEqual(Decimal(before["total"]), Decimal("1000"))
        after = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(after["total"]), Decimal("0"))

    def test_reversed_purchase_invoice_appears_before_its_reversal_date_only(self):
        invoice = self._buy_and_reverse()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        before = ap_aging(self.company, self.today - datetime.timedelta(days=1))
        self.assertEqual(Decimal(before["total"]), Decimal("1000"))
        after = ap_aging(self.company, self.today)
        self.assertEqual(Decimal(after["total"]), Decimal("0"))
