"""سلفة وهمية من إيصال موزَّع بالكامل (اكتُشف بسيناريو السنتين، ٢٧ ديسمبر).

الحالة من التشغيل: عميل عنده سلفة 500 قائمة (من إيصال سابق)، ثم إيصال
جديد موزَّع **بالكامل** على فاتورة 6,000. البرنامج سجّل سلفة 500 جديدة
لأنه قارن مبلغ الإيصال بـ`customer_outstanding` (صافي المستحق بعد خصم
السلفة القائمة) بدل مستحق الفواتير، فطلع «زائد» 500.

الأثر في الدفاتر: 1100 يبقى فيه 500 مدين بلا فاتورة تحمله، و2140 يتضاعف
(1,000 بدل 500).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, trial_balance
from partners.models import Supplier
from partners.services import create_customer_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import CustomerAdvance, SalesInvoice
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class FullyAllocatedReceiptAdvanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل السلفة", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق السلفة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )

    def _stock(self, product, quantity):
        supplier = getattr(self, "_supplier", None)
        if supplier is None:
            supplier = Supplier.objects.create(company=self.company, name="مورّد السلفة", opening_balance=Decimal("0"))
            self._supplier = supplier
        purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PI-{product.sku}",
            invoice_date=self.today,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=purchase,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(purchase, user=self.user)

    def _invoice(self, total):
        from retail.models import Product, SalesInvoiceLine

        product = Product.objects.create(
            company=self.company,
            name=f"صنف {total}",
            sku=f"SKU-{total}",
            purchase_price=Decimal("1"),
            sale_price=Decimal("1"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            status=SalesInvoice.Status.DRAFT,
        )
        self._stock(product, "2")
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("1"),
            unit_price=Decimal(total),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _balance(self, code):
        rows = trial_balance(self.company)["rows"]
        for row in rows:
            if row["code"] == code:
                return Decimal(str(row["balance"]))
        return Decimal("0")

    def test_receipt_allocated_in_full_does_not_create_a_second_advance(self):
        # فاتورة 1,000 أولًا، ثم سلفة قائمة 500 بلا فاتورة (قبض زائد سابق).
        invoice = self._invoice("1000")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("500"),
            receipt_date=self.today,
            created_by=self.user,
            manual_allocations=True,
        )
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)

        # ثم إيصال موزَّع على الفاتورة بالكامل.
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            receipt_date=self.today,
            allocations=[{"invoice": invoice.pk, "amount": "1000"}],
            created_by=self.user,
        )
        # إيصال موزَّع بالكامل ما يولّدش سلفة تانية، وما بيرجعش تحذير
        # «زيادة بصفر» يوعد بسلفة مش هتتسجل.
        self.assertEqual((getattr(receipt, "warning_ar", "") or ""), "")
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(self._balance("1100"), Decimal("0"))
        self.assertEqual(self._balance("2140"), Decimal("-500"))

    def test_partial_allocation_advances_only_the_unallocated_part(self):
        invoice = self._invoice("1000")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1400"),
            receipt_date=self.today,
            allocations=[{"invoice": invoice.pk, "amount": "1000"}],
            created_by=self.user,
            manual_allocations=True,
        )
        advances = CustomerAdvance.objects.filter(company=self.company)
        self.assertEqual(advances.count(), 1)
        self.assertEqual(advances.first().amount, Decimal("400.00"))
        self.assertEqual(self._balance("1100"), Decimal("0"))
        self.assertEqual(self._balance("2140"), Decimal("-400"))
