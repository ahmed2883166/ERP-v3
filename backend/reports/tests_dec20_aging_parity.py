"""بنود ١٧٧/١٧٨/١٧٩: الأعمار تطابق 1100/2000 في المسار المجمّع.

- ١٧٧: مرتجع مربوط معكوس كان يُخصم من فاتورته بعد تاريخ عكسه أيضًا
  (الخريطة المجمّعة تُبنى قبل تصفية الفعّال) — أعمار 6,000 ودفتر 10,000.
- ١٧٨/١٧٩: تحقّق عكسي — الباقي غير المخصص من إيصال/دفعة مخصصة جزئيًا
  يُسجَّل مستند دفعة مقدمة (١١٠٠/٢٠٠٠ مقابل ٢١٤٠/٢١٥٠)، فيبقى في رصيد
  الحساب الرقابي. إدخاله في مجمع السداد يخصمه مرتين؛ التست يثبّت أن
  الأعمار تساوي الدفتر (100,000) فلا يُعاد "إصلاحها" بالخطأ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, trial_balance
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import ap_aging, ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn
from retail.services import create_customer_receipt, post_sales_invoice, post_sales_return, reverse_sales_return
from retail.tests import make_company
from treasury.models import TreasuryAccount


def _gl(company, code, as_of):
    rows = trial_balance(company, date_to=as_of)["rows"]
    for row in rows:
        if row["code"] == code:
            return Decimal(str(row["debit"] or 0)) - Decimal(str(row["credit"] or 0))
    return Decimal("0")


class AgingPrefetchParityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل مطابقة", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد مطابقة", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مطابقة",
            sku="P-PAR-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5000"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="aging-parity",
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك المطابقة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )

    def _sales_invoice(self, quantity, unit_price, number):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=40),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal(unit_price),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_reversed_linked_return_does_not_reduce_aging_after_its_reversal(self):
        invoice = self._sales_invoice("100", "100", "SI-PAR-1")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today - datetime.timedelta(days=10),
        )
        ret.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("40"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        reverse_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        aging = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("10000.00"))
        self.assertEqual(Decimal(aging["total"]), _gl(self.company, "1100", self.today))

    def test_partially_allocated_receipt_remainder_reaches_aging(self):
        self._sales_invoice("1200", "100", "SI-PAR-2")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("50000"),
            receipt_date=self.today - datetime.timedelta(days=5),
            allocations=[{"invoice": SalesInvoice.objects.get(number="SI-PAR-2").pk, "amount": Decimal("20000")}],
            created_by=self.user,
            manual_allocations=True,
        )
        aging = ar_aging(self.company, self.today)
        # الباقي 30,000 مسجَّل دفعة مقدمة (مدين 1100) — الأعمار تساوي الدفتر.
        self.assertEqual(Decimal(aging["total"]), Decimal("100000.00"))
        self.assertEqual(Decimal(aging["total"]), _gl(self.company, "1100", self.today))

    def test_partially_allocated_supplier_payment_remainder_reaches_aging(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-PAR-1",
            invoice_date=self.today - datetime.timedelta(days=40),
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1200"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            amount=Decimal("50000"),
            payment_date=self.today - datetime.timedelta(days=5),
            allocations=[{"invoice": invoice.pk, "amount": Decimal("20000")}],
            user=self.user,
            manual_allocations=True,
        )
        aging = ap_aging(self.company, self.today)
        # الباقي 30,000 مسجَّل دفعة مقدمة للمورّد (دائن 2000) — مطابق للدفتر.
        self.assertEqual(Decimal(aging["total"]), Decimal("100000.00"))
        self.assertEqual(Decimal(aging["total"]), -_gl(self.company, "2000", self.today))
