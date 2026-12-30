"""بند ٧ من ورقة القرار: قبض بلا تخصيص لا يمرّ بصمت.

المبلغ كله كان يصير دفعة مقدمة بلا أي تنبيه، فيظن المستخدم أنه سدّد
فواتير. المطلوب تحذير صريح لا رفض: النقد استُلم فعلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Customer
from retail.models import CustomerAdvance, Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.costing import receive_stock
from treasury.models import TreasuryAccount


class UnallocatedReceiptWarningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق بند ٧",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف ٧",
            sku="P-7",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
        )

    def _customer(self, name, opening="0"):
        return Customer.objects.create(company=self.company, name=name, opening_balance=Decimal(opening))

    def _invoice(self, customer, qty="1"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_receipt_without_any_open_invoice_warns(self):
        customer = self._customer("عميل بلا فواتير")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("500"),
            created_by=self.user,
        )
        self.assertIn("غير مخصَّص", receipt.warning_ar)
        self.assertIn("500", receipt.warning_ar)
        # ولم يُرفض: القبض اتسجل والمبلغ صار مقدمة.
        self.assertEqual(receipt.amount, Decimal("500"))
        self.assertTrue(CustomerAdvance.objects.filter(company=self.company, customer=customer).exists())

    def test_fully_allocated_receipt_has_no_warning(self):
        customer = self._customer("عميل بفاتورة")
        self._invoice(customer, "1")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("100"),
            created_by=self.user,
        )
        self.assertEqual(receipt.warning_ar, "")
