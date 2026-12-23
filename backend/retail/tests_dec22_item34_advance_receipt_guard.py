"""بند ٣٤ (خطر محتمل/قرار قاعدة عمل) — إيصال بعد شيك مقدمة يُرفض بسقف المستحق.

التقرير: عميل له شيك مقدمة ثم إيصال 2,000 والمستحق المحسوب 1,000 ⇒ رفض
«المبلغ أكبر من المستحق». الحكم في التقرير: «قد يكون حارسًا صحيحًا إن كانت
المقدمة غطت الذمة؛ لا يُحسب عطلًا مؤكدًا قبل تأكيد القاعدة».

هذا التست يوثّق السلوك الحالي (بعد إصلاح بند ١) لا يغيّره: الشيك المؤجل
المستلَم يسدد الذمة في الدفتر (بند ٣٢: مدين أوراق قبض / دائن 1100)، فما
يزيد عن المتبقي نقدًا ليس تحصيلًا بل رصيد لصالح العميل — ومسارُه التخصيص
اليدوي/الدفعة المقدمة، لا إيصال بلا تخصيص.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from cheques.models import Cheque
from cheques.services import create_cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount
from accounting.services import get_account


class AdvanceChequeReceiptGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٣٤",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف ٣٤",
            sku="P-34",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="item34",
        )

    def test_receipt_above_the_remaining_after_an_advance_cheque_is_refused(self):
        customer = create_customer_with_opening(company=self.company, name="عميل ٣٤", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SI-34",
            invoice_date=self.today - datetime.timedelta(days=10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("160"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()

        # شيك مقدمة 15,000 على رصيد العميل — يخفض الذمة إلى 1,000 في الدفتر.
        create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-34-ADV",
            bank_name="بنك مصر",
            amount=Decimal("15000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=20),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("1000.00"))

        # نقدًا 2,000 > المتبقي 1,000 ⇒ رفض (الزيادة رصيد لصالح العميل).
        with self.assertRaises(ValueError) as ctx:
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=customer,
                treasury_account=self.bank,
                amount=Decimal("2000"),
                created_by=self.user,
            )
        self.assertIn("أكبر من المستحق على العميل", str(ctx.exception))
        self.assertIn("شاشة الدفعات المقدمة", str(ctx.exception))

        # التحصيل في حدود المتبقي يمرّ.
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("1000"),
            created_by=self.user,
        )
        self.assertEqual(receipt.amount, Decimal("1000.00"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("0.00"))
