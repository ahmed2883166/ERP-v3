"""دفعة إصلاح 3 — أصول-10/11: مقدم عميل.

- تخصيص بتاريخ مستقبلي مرفوض (كان يُقيد اليوم فيسدّد ذمة قبل أوانه).
- اعتراف عُكس في فترة لاحقة ثم إعادة اعتراف في الشهر الأصلي مرفوض
  (يضاعف إيراد الشهر الأصلي)؛ البديل بتاريخ العكس أو بعده يعمل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    allocate_customer_advance,
    create_customer_advance,
    post_sales_invoice,
    recognize_customer_advance,
    reverse_customer_advance_recognition,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class AdvanceMediumFix3Tests(TestCase):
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
                {"account": get_account(cls.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            branch=cls.branch,
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="F3", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="F3-1",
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
        cls.advance = create_customer_advance(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            treasury_account=cls.treasury,
            amount=Decimal("8000"),
            advance_date=datetime.date(2026, 10, 1),
            created_by=cls.user,
        )

    def test_future_allocation_refused(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            allocate_customer_advance(
                self.advance,
                invoice=self.invoice,
                amount=Decimal("500"),
                allocation_date=self.today + datetime.timedelta(days=30),
                created_by=self.user,
            )

    def test_rerecognition_in_original_month_after_later_reversal_refused(self):
        recognition = recognize_customer_advance(
            self.advance,
            amount=Decimal("8000"),
            recognition_date=datetime.date(2026, 10, 15),
            created_by=self.user,
        )
        reverse_customer_advance_recognition(recognition, created_by=self.user, entry_date=datetime.date(2026, 11, 15))
        with self.assertRaisesMessage(ValueError, "تضاعف إيراده"):
            recognize_customer_advance(
                self.advance,
                amount=Decimal("8000"),
                recognition_date=datetime.date(2026, 10, 20),
                created_by=self.user,
            )
        # البديل بتاريخ قيد العكس يعمل ولا يضاعف أكتوبر.
        replacement = recognize_customer_advance(
            self.advance,
            amount=Decimal("8000"),
            recognition_date=datetime.date(2026, 11, 15),
            created_by=self.user,
        )
        self.assertEqual(replacement.amount, Decimal("8000"))
