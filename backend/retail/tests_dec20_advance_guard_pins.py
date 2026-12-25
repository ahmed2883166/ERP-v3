"""تثبيت حرّاس الدفعات المقدمة (بند ٢٣ — غير قابل للتكرار، الحرّاس سليمة).

البند في الجرد: «عكس وإعادة اعتراف/إطفاء يضاعفان ٨٬٠٠٠ إلى ١٦٬٠٠٠،
وحارس مستحق يرفض كاذبًا بعد عكس فاتورة». جرّبنا المسارات الأربعة على
main فلم تتضاعف ولم يرفض أي حارس كاذبًا؛ هذه التستات تثبّت السلوك
الصحيح حتى لا ينحدر بصمت بعد أشهر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, post_journal
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import (
    CustomerAdvance,
    CustomerAdvanceAllocation,
    Product,
    SalesInvoice,
    SalesInvoiceLine,
)
from retail.services import (
    allocate_customer_advance,
    create_customer_advance,
    post_sales_invoice,
    recognize_customer_advance,
    reverse_customer_advance_allocation,
    reverse_customer_advance_recognition,
    reverse_sales_invoice,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class AdvanceGuardPinTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل حرّاس", opening_balance=0)
        cls.today = datetime.date.today()
        cls.past = cls.today - datetime.timedelta(days=10)
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_journal(
            company=cls.company,
            entry_date=cls.past,
            description="رصيد نقدي افتتاحي",
            lines=[
                {"account": get_account(cls.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            branch=cls.branch,
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="PIN", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف حرّاس",
            sku="PIN-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            warehouse=cls.warehouse,
            movement_date=cls.past,
        )

    def _advance(self, amount=Decimal("8000")):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=amount,
            advance_date=self.today,
            created_by=self.user,
        )

    def _posted_invoice(self, quantity=Decimal("40")):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=quantity, unit_price=Decimal("200")
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_recognize_reverse_rerecognize_does_not_double(self):
        advance = self._advance()
        self.assertEqual(_balance(self.company, "2140"), Decimal("-8000.00"), "الدفعة المقدمة التزام دائن")
        first = recognize_customer_advance(
            advance, amount=Decimal("8000"), recognition_date=self.today, created_by=self.user
        )
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"), "الاعتراف يفرّغ الالتزام")
        self.assertEqual(advance.recognized_amount, Decimal("8000.00"))

        reverse_customer_advance_recognition(first, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("-8000.00"), "عكس الاعتراف يعيد الالتزام كاملًا")
        self.assertEqual(_balance(self.company, "4000"), Decimal("0.00"))
        self.assertEqual(advance.recognized_amount, Decimal("0.00"))

        recognize_customer_advance(advance, amount=Decimal("8000"), recognition_date=self.today, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"), "إعادة الاعتراف مرة واحدة فقط")
        self.assertEqual(_balance(self.company, "4000"), Decimal("-8000.00"), "لا إيراد مضاعف (١٦٬٠٠٠)")
        self.assertEqual(advance.recognized_amount, Decimal("8000.00"))

    def test_allocate_reverse_reallocate_does_not_double(self):
        invoice = self._posted_invoice()
        advance = self._advance()
        first = allocate_customer_advance(advance, invoice=invoice, amount=Decimal("8000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"))

        reverse_customer_advance_allocation(first, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("-8000.00"))
        self.assertEqual(advance.allocated_amount, Decimal("0.00"))

        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("8000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(_balance(self.company, "2140"), Decimal("0.00"), "إعادة التخصيص مرة واحدة فقط")
        self.assertEqual(advance.allocated_amount, Decimal("8000.00"))
        self.assertEqual(advance.status, CustomerAdvance.Status.ALLOCATED)

    def test_reverse_invoice_refused_with_live_allocation_allowed_after(self):
        invoice = self._posted_invoice()
        advance = self._advance()
        allocation = allocate_customer_advance(advance, invoice=invoice, amount=Decimal("8000"), created_by=self.user)

        with self.assertRaisesMessage(Exception, "عليها تخصيص دفعة مقدمة"):
            reverse_sales_invoice(invoice, created_by=self.user, reason="تجربة")

        reverse_customer_advance_allocation(allocation, created_by=self.user)
        self.assertEqual(CustomerAdvanceAllocation.objects.filter(invoice=invoice).exclude(reversed=True).count(), 0)
        # بعد عكس التخصيص لا يرفض الحارس كاذبًا: عكس الفاتورة ينجح.
        reverse_sales_invoice(invoice, created_by=self.user, reason="تجربة")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
