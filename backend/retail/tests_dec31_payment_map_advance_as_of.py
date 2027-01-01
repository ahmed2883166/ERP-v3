"""خريطة سداد الفواتير: تخصيص مقدم أُعكس لاحقًا لا يعود في تقرير تاريخي (٣١ ديسمبر).

قاعدة المسارين واحدة: العكس يمسح التخصيص من **كل** التواريخ، لا من تاريخ
العكس ورايعًا — وإلا اختلف تقرير تاريخي عن حركة الحساب في نفس اللحظة.
التست يثبت أن التخصيص يُحسب قبل العكس، ويختفي من نفس تاريخ القطع بعد
العكس (لا يظهر «مسددًا» بمقدم اتعكس).
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from django.test import TestCase
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from retail.services import (
    create_customer_advance,
    post_sales_invoice,
    reverse_customer_advance_allocation,
    sales_invoice_payment_map,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


class AdvanceAllocationAsOfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل مقدم تاريخي", opening_balance=Decimal("0")
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تاريخي",
            sku="ADV-ASOF-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق تاريخي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.day = datetime.date.today()

    def setUp(self):
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _allocate(self):
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("10000"),
            advance_date=self.day,
            created_by=self.user,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("20"), unit_price=Decimal("500"), tax_rate=Decimal("0")
        )
        invoice = post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_allocation_counts_before_reversal_and_disappears_after_it(self):
        invoice = self._allocate()
        allocation = invoice.advance_allocations.get()

        before = sales_invoice_payment_map(self.company, [invoice], as_of_date=self.day)[invoice.pk]
        self.assertEqual(before["payment_status"], "paid", "التخصيص القائم يسدد الفاتورة")
        self.assertEqual(before["remaining_amount"], Decimal("0"))

        reverse_customer_advance_allocation(allocation, created_by=self.user, entry_date=self.day)

        after = sales_invoice_payment_map(self.company, [invoice], as_of_date=self.day)[invoice.pk]
        self.assertEqual(
            after["payment_status"],
            "unpaid",
            "العكس يمسح التخصيص من كل التواريخ — التقرير التاريخي لا يرى سدادًا اتعكس",
        )
        self.assertEqual(after["remaining_amount"], Decimal("10000"))

    def test_unallocated_advance_does_not_mark_the_invoice_paid(self):
        invoice = self._allocate()
        allocation = invoice.advance_allocations.get()
        reverse_customer_advance_allocation(allocation, created_by=self.user, entry_date=self.day)

        state = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]

        self.assertEqual(state["payment_status"], "unpaid")
        self.assertEqual(state["paid_amount"], Decimal("0"))
