"""سقف الدفعة المقدمة: أساس واحد (صافي الالتزام في 2140) للتخصيص والرد معًا.

العيب: `allocated_amount` و`refunded_amount` إجماليان (شاملان الضريبة)،
و`recognized_amount` صافٍ. فكان سقف الرد يطرح إجمالي التخصيص من الصافي
(الضريبة تُخصم مرتين ← سقف أقل من الحقيقي، فيُرفض رد مشروع)، وسقف التخصيص
يطرح الصافي من الإجمالي (الضريبة لا تُخصم أصلًا ← سقف أعلى من الحقيقي،
فتُقبل زيادة على رصيد 2140).

مثال المالك الأول: مقدم 1,140 شاملًا 140 ضريبة (صافي الالتزام 1,000)،
تخصيص 570 إجماليًا يستهلك 500 صافيًا، فيبقى 500 صافيًا = 570 إجمالًا.
الرمز القديم كان يعطي 430 صافيًا وسقفًا 490.20.

ومثاله الثاني: بعد اعتراف 500 صافيًا يبقى في 2140 خمس مئة، فتخصيص 285
إجماليًا يستهلك 250 صافيًا و35 من 2100. القديم كان يسمح بـ 355.

القاعدة المختارة: الصافي في 2140، والإجمالي مشتق منه بنسبة الدفعة — وهو
نفس ما تقيده القيود: التخصيص/الرد مدين 2140 بصافيه ومدين 2100 بحصة ضريبته.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from retail.services import (
    advance_refundable,
    allocate_customer_advance,
    create_customer_advance,
    post_sales_invoice,
    recognize_customer_advance,
    refund_customer_advance,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من كل سطور القيود (الأصل + العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class AdvanceCapBasisTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل سقف", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV-CAP-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("200"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _invoice(self, total="2000", day=None):
        """فاتورة آجلة بلا ضريبة بإجمالي مطلوب — ذمة تُخصَّص عليها الدفعة."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("1"), unit_price=Decimal(total), tax_rate=Decimal("0")
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _advance(self, amount="1140", rate="14", day=None):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=day or self.today,
            created_by=self.user,
            tax_rate=Decimal(rate),
        )

    # 1) مثال المالك الأول: تخصيص إجمالي 570 لا يخفض سقف الرد إلى 490.20.
    def test_refund_cap_after_gross_allocation_is_the_real_gross_remaining(self):
        invoice = self._invoice("2000")
        advance = self._advance()  # 1,140 شاملًا 140 ضريبة
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("570"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("570"))
        # 2140 استهلك 500 صافيًا فقط (70 من الضريبة خرجت إلى 2100).
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-500"))
        self.assertEqual(advance_refundable(advance), Decimal("570.00"))
        self.assertEqual(advance.net_unconsumed_amount, Decimal("570.00"))
        # الرد المشروع يمر، والزيادة عليه تُرفض.
        refund_customer_advance(advance, amount=Decimal("570"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.refunded_amount, Decimal("570"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))

    # 2) تخصيصان ورد واحد: السقف يتبع الرصيد الصافي المتبقي لا الإجمالي المطروح.
    def test_two_allocations_and_one_refund(self):
        invoice = self._invoice("2000")
        advance = self._advance()
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("285"), created_by=self.user)
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("285"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("570"))
        self.assertEqual(advance_refundable(advance), Decimal("570.00"))
        refund_customer_advance(advance, amount=Decimal("285"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance_refundable(advance), Decimal("285.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-250"))
        refund_customer_advance(advance, amount=Decimal("285"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance_refundable(advance), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        with self.assertRaises(ValueError):
            refund_customer_advance(advance, amount=Decimal("0.01"), created_by=self.user)

    # 3) دفعة بلا ضريبة: الصافي = الإجمالي، والسقف هو المتبقي نفسه.
    def test_untaxed_advance_cap_is_the_plain_remaining(self):
        invoice = self._invoice("2000")
        advance = self._advance(amount="1000", rate="0")
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("400"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance_refundable(advance), Decimal("600.00"))
        self.assertEqual(advance_refundable(advance), -gl_balance(self.company, "2140"))
        refund_customer_advance(advance, amount=Decimal("600"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance_refundable(advance), Decimal("0.00"))
        with self.assertRaises(ValueError):
            refund_customer_advance(advance, amount=Decimal("0.01"), created_by=self.user)

    # 4) مثال المالك الثاني: بعد اعتراف 500 وتخصيص 285 لا يبقى إلا 285 إجماليًا.
    def test_allocation_cap_after_recognition_and_allocation_is_the_real_remaining(self):
        invoice = self._invoice("2000")
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("500"), created_by=self.user, allow_unlinked=True)
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("285"), created_by=self.user)
        advance.refresh_from_db()
        # 2140 = 1,000 − 500 اعترافًا − 250 صافيًا من التخصيص.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-250"))
        self.assertEqual(advance_refundable(advance), Decimal("285.00"))
        # القديم كان يطرح الصافي من الإجمالي فيعطي 355 ويقبل تخصيصًا أكبر من رصيد 2140.
        with self.assertRaises(ValueError):
            allocate_customer_advance(advance, invoice=invoice, amount=Decimal("300"), created_by=self.user)
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("285"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("570"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(advance_refundable(advance), Decimal("0.00"))

    # 5) التخصيص التلقائي عند الترحيل يستخدم نفس السقف (لا يتجاوز رصيد 2140).
    def test_auto_allocation_on_posting_respects_the_net_basis(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("500"), created_by=self.user, allow_unlinked=True)
        invoice = self._invoice("1000")
        allocation = invoice.advance_allocations.get()
        # القديم كان يطرح الاعتراف (صافيًا) من الإجمالي فيأخذ 640 من 2140 وهي لا تحتمل إلا 500.
        self.assertEqual(allocation.amount, Decimal("570"))
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("570"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("430"))

    # 6) الاعتراف والتخصيص والرد معًا: السقف = صافي 2140 مُعادًا لإجماليه.
    def test_recognition_allocation_and_refund_together(self):
        invoice = self._invoice("2000")
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("300"), created_by=self.user, allow_unlinked=True)
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("342"), created_by=self.user)
        refund_customer_advance(advance, amount=Decimal("114"), created_by=self.user)
        advance.refresh_from_db()
        # صافي 2140 = 1,000 − 300 − 300 − 100 = 300، وإجماليه بنسبة الدفعة 342.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-300"))
        self.assertEqual(advance_refundable(advance), Decimal("342.00"))
        refund_customer_advance(advance, amount=Decimal("342"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(advance_refundable(advance), Decimal("0.00"))
