"""بند ٣٤ (بعد قرار ٢٥ كانون الأول ٢٠٢٦): الإيصال الزائد عن المستحق.

التاريخ: كان الحارس يرفض الإيصال الزائد «المبلغ أكبر من المستحق». قرار
أحمد (١٩ كانون الأول: «العميل دفع ومفيش فاتورة. لا توقفنى») ثم قرار ٢٥
كانون الأول: **يُقبل** الزائد دفعة مقدمة للعميل مع تنبيه صريح، ولا يوقف
المستخدم عن تسجيل نقد استلمه فعلًا. الباقي غير الموزَّع يُستهلك في أول
فاتورة، فيطابق المستحق رصيد 1100 (١,٠٠٠ دائن هنا) بدل مستحق وهمي.

السيناريو بأرقام التقرير: فاتورة 16,000، شيك مقدمة 15,000، إيصال 2,000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import create_cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.models import CustomerAdvance
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount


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

    def _customer_with_advance(self, name):
        customer = create_customer_with_opening(company=self.company, name=name, opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=f"SI-34-{customer.pk}",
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
            cheque_number=f"CH-34-{customer.pk}",
            bank_name="بنك مصر",
            amount=Decimal("15000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=20),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        return customer

    def test_excess_receipt_is_accepted_as_an_advance_with_a_clear_warning(self):
        customer = self._customer_with_advance("عميل ٣٤")
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("1000.00"))

        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("2000"),
            created_by=self.user,
        )
        # المستند سُجّل فعلًا — لا رفض لنقد استلمه المستخدم.
        self.assertEqual(receipt.amount, Decimal("2000.00"))
        self.assertIn("دفعة مقدمة", receipt.warning_ar)
        self.assertIn("1000", receipt.warning_ar)

        # قرار ٢٥ ديسمبر: الزائد 1,000 يُرحَّل دفعة مقدمة مستندية على 2140
        # (مدين 1100 / دائن 2140) لا رصيدًا سالبًا على حساب العملاء، فحساب
        # العملاء يعبّر عن الذمم وحدها ويطابق الدفتر عند صفر.
        # تعديل مقصود ٢٦ ديسمبر: `customer_outstanding` كان يقرأ −1,000
        # لأنه يجمع (فواتير − تحصيل) ولا يخصم نصيب الإيصال الذي صار مقدمة؛
        # فتقرير الأعمار يقول صفر والشاشة تقول −1,000 لنفس العميل. القرار:
        # الدفتر هو الحكم — 1100 صفر ⇒ المستحق صفر، والمقدمة تُعرض في
        # عمود 2140 المستقل. (البند: أعمار سالبة بعد مقدمة مستهلكة.)
        outstanding = customer_outstanding(self.company, customer)
        self.assertEqual(outstanding, Decimal("0.00"))
        ledger = sum(
            (row.debit - row.credit for row in effective_journal_lines(self.company).filter(account__code="1100")),
            Decimal("0"),
        )
        self.assertEqual(ledger, Decimal("0"))
        advance = CustomerAdvance.objects.get(company=self.company, customer=customer, source_receipt=receipt)
        self.assertEqual(advance.amount, Decimal("1000.00"))
        advance_ledger = sum(
            (row.debit - row.credit for row in effective_journal_lines(self.company).filter(account__code="2140")),
            Decimal("0"),
        )
        self.assertEqual(advance_ledger, Decimal("-1000.00"))

    def test_receipt_within_the_remaining_amount_has_no_warning(self):
        customer = self._customer_with_advance("عميل ٣٤ ب")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("1000"),
            created_by=self.user,
        )
        self.assertEqual(receipt.warning_ar, "")
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("0.00"))

    def test_manual_allocation_without_invoices_warns_that_it_is_an_advance(self):
        """التوزيع اليدوي مسار المستخدم الصريح — لا تنبيه «زائد عن المستحق»،
        لكن إيصالًا بلا أي تخصيص يُنبَّه صريحًا أنه صار دفعة مقدمة
        (بند ورقة القرار ٧)."""
        customer = self._customer_with_advance("عميل ٣٤ ج")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("2000"),
            manual_allocations=True,
            created_by=self.user,
        )
        self.assertIn("غير مخصَّص", receipt.warning_ar)
        self.assertNotIn("يزيد عن المستحق", receipt.warning_ar)
        # نفس التعديل المقصود ٢٦ ديسمبر: الإيصال اليدوي بلا تخصيص صار كله
        # مقدمة على 2140 (2,000)، فحساب العميل 1100 يحمل الفاتورة المفتوحة
        # 1,000 وحدها ⇒ المستحق 1,000 (كان −1,000: خصم المقدمة من الذمة).
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("1000.00"))
