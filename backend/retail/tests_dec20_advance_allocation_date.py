"""تخصيص دفعة مقدمة بتاريخ قبل الفاتورة (بند ٢٤).

التخصيص يقفل 2140 (مدين) و1100 (دائن). لو تاريخه أقدم من تاريخ
الفاتورة، يقع الأثر في فترة قبل وجود الفاتورة: ذمة تظهر مسددة وقيد
التزام مدين في شهر لم يكن فيه التزام. الحارس: تاريخ التخصيص لا يسبق
تاريخ الفاتورة ولا تاريخ الدفعة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening
from retail.models import SalesInvoice, SalesInvoiceLine
from retail.services import allocate_customer_advance, create_customer_advance, post_sales_invoice
from retail.costing import receive_stock
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class AdvanceAllocationDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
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
                {"account": get_account(cls.company, "1000"), "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            branch=cls.branch,
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="ADV", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            warehouse=cls.warehouse,
            movement_date=cls.past,
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("5"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)
        # الدفعة بعد ترحيل الفاتورة: لا تُستهلك تلقائيًا، فالتخصيص يدوي.
        cls.advance = create_customer_advance(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            treasury_account=cls.treasury,
            amount=Decimal("5000"),
            advance_date=cls.past,
            created_by=cls.user,
        )

    def test_allocation_date_before_invoice_date_is_refused(self):
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ الفاتورة"):
            allocate_customer_advance(
                self.advance,
                invoice=self.invoice,
                amount=Decimal("500"),
                allocation_date=self.today - datetime.timedelta(days=3),
                created_by=self.user,
            )

    def test_allocation_on_invoice_date_passes(self):
        allocation = allocate_customer_advance(
            self.advance,
            invoice=self.invoice,
            amount=Decimal("500"),
            allocation_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(allocation.amount, Decimal("500"))
