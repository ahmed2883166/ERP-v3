"""مراجعة 15 ديسمبر — دفعات العملاء المقدمة (2140): ربط محاسبي فعلي بالفاتورة.

العيب: مقدم 10,000 يُقبض على 2140، ثم فاتورة آجلة 10,000، ثم «اعتراف
بالإيراد» على الفاتورة نفسها (ربط مرجعي بلا قيد تسوية) → إيراد 20,000
وذمة 10,000 باقية رغم سدادها.

المعالجة: تخصيص حقيقي بمبلغ (CustomerAdvanceAllocation) يُرحَّل
مدين 2140 / دائن 1100 عند ترحيل الفاتورة، فلا إيراد ثانيًا ولا ذمة
باقية. والاعتراف بالإيراد بلا فاتورة يبقى قرارًا محاسبيًا منفصلًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account, reverse_journal
from audit.models import AuditLog
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import invoice_revaluation_preview
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import CustomerAdvance, CustomerAdvanceAllocation, Product, SalesInvoice
from retail.services import (
    allocate_customer_advance,
    create_customer_advance,
    create_customer_receipt,
    post_sales_invoice,
    recognize_customer_advance,
    refund_customer_advance,
    reverse_customer_advance,
    reverse_customer_advance_allocation,
    reverse_customer_advance_refund,
    reverse_sales_invoice,
    set_customer_advance_auto_allocation_lock,
    sales_invoice_payment_map,
)
from retail.tests import make_company
from reports.services import partner_statement
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من كل سطور القيود (الأصل + العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class CustomerAdvanceAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مقدم", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV-ALLOC-1",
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
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _advance(self, amount="10000", day=None):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=day or self.today,
            created_by=self.user,
        )

    def _invoice(self, total="10000", day=None, qty="20"):
        """فاتورة آجلة بإجمالي مطلوب (سعر الوحدة 500 بلا ضريبة)."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        unit = Decimal(total) / Decimal(qty)
        invoice.lines.create(product=self.product, quantity=Decimal(qty), unit_price=unit, tax_rate=Decimal("0"))
        return invoice

    def _post(self, invoice):
        return post_sales_invoice(invoice, created_by=self.user)

    # 1) العيب الأصلي: إيراد مضاعف وذمة باقية رغم السداد.
    def test_advance_covering_invoice_posts_no_double_revenue_and_no_ar(self):
        self._advance("10000")
        invoice = self._post(self._invoice("10000"))
        # الإيراد مرة واحدة من قيد الفاتورة.
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-10000"))
        # الذمة سُدّت بالدفعة المقدمة، والالتزام أُطفئ.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        allocation = invoice.advance_allocations.get()
        self.assertEqual(allocation.amount, Decimal("10000"))
        self.assertIsNotNone(allocation.journal_entry_id)
        self.assertEqual(
            CustomerAdvance.objects.get().status,
            CustomerAdvance.Status.ALLOCATED,
        )
        # الفاتورة تظهر مسددة في خريطة السداد.
        state = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(state["payment_status"], "paid")
        self.assertEqual(state["remaining_amount"], Decimal("0"))

    # 2) تعدد دفعات مقدمة على فاتورة واحدة.
    def test_multiple_advances_on_one_invoice(self):
        self._advance("4000")
        self._advance("6000")
        invoice = self._post(self._invoice("10000"))
        self.assertEqual(invoice.advance_allocations.count(), 2)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-10000"))
        for advance in CustomerAdvance.objects.all():
            self.assertEqual(advance.status, CustomerAdvance.Status.ALLOCATED)

    # 3) تخصيص جزئي: جزء من الدفعة يسدّد الفاتورة والباقي التزام قائم.
    def test_partial_allocation_leaves_advance_open(self):
        advance = self._advance("10000")
        self._post(self._invoice("4000"))
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("4000"))
        self.assertEqual(advance.remaining_amount, Decimal("6000"))
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_ALLOCATED)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-6000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-4000"))

    # 4) منع تجاوز قيمة الفاتورة — فرديًا وتراكميًا.
    def test_allocation_cannot_exceed_invoice_value(self):
        advance = self._advance("10000")
        invoice = self._post(self._invoice("4000"))
        # الفاتورة مسدَّدة بالكامل تلقائيًا: لا متبقي لتخصيص إضافي.
        with self.assertRaises(ValueError) as ctx:
            allocate_customer_advance(advance, invoice=invoice, amount=Decimal("1"), created_by=self.user)
        self.assertIn("المتبقي على الفاتورة", str(ctx.exception))

    def test_cumulative_allocations_cannot_exceed_invoice_value(self):
        # فاتورة 10,000 مغطاة جزئيًا (4,000)، ثم محاولة تخصيص 7,000.
        advance = self._advance("10000")
        invoice = self._post(self._invoice("4000"))
        with self.assertRaises(ValueError):
            allocate_customer_advance(advance, invoice=invoice, amount=Decimal("7000"), created_by=self.user)
        # ولا تخصيصان كل واحد 8,000 على فاتورة 10,000: الثاني مرفوض.
        advance_b = self._advance("8000")
        invoice_b = self._post(self._invoice("10000", qty="20"))
        # الأول استُهلك تلقائيًا بالكامل (10,000) فلا متبقي.
        with self.assertRaises(ValueError):
            allocate_customer_advance(advance_b, invoice=invoice_b, amount=Decimal("8000"), created_by=self.user)

    # 5) عكس الفاتورة ممنوع قبل عكس التخصيص، ثم يعيد الالتزام.
    def test_invoice_reversal_blocked_until_allocation_reversed(self):
        advance = self._advance("10000")
        invoice = self._post(self._invoice("10000"))
        with self.assertRaises(ValueError) as ctx:
            reverse_sales_invoice(invoice, created_by=self.user)
        self.assertIn("تخصيص دفعة مقدمة", str(ctx.exception))
        allocation = invoice.advance_allocations.get()
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(advance.allocated_amount, Decimal("0"))
        # التخصيص عُكس: الالتزام عاد والذمة عادت على الفاتورة القائمة.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("10000"))
        reverse_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))

    # 6) عكس التخصيص وحده يعيد الالتزام والذمة.
    def test_allocation_reversal_restores_liability_and_receivable(self):
        advance = self._advance("10000")
        invoice = self._post(self._invoice("10000"))
        allocation = invoice.advance_allocations.get()
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        allocation.refresh_from_db()
        advance.refresh_from_db()
        self.assertTrue(allocation.reversed)
        self.assertEqual(advance.allocated_amount, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("10000"))
        with self.assertRaises(ValueError):
            reverse_customer_advance_allocation(allocation, created_by=self.user)

    # 7) عكس قيد التخصيص من دفتر اليومية يزامن السجل والدفعة.
    def test_direct_journal_reversal_syncs_allocation(self):
        advance = self._advance("10000")
        invoice = self._post(self._invoice("10000"))
        allocation = invoice.advance_allocations.get()
        reverse_journal(allocation.journal_entry, created_by=self.user)
        allocation.refresh_from_db()
        advance.refresh_from_db()
        self.assertTrue(allocation.reversed)
        self.assertEqual(advance.allocated_amount, Decimal("0"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))

    # 8) الاعتراف بالإيراد مقابل فاتورة مرفوض (مصدر الإيراد المضاعف).
    def test_recognition_against_invoice_refused(self):
        # الفاتورة أولًا (بلا مقدم) ثم دفعة مقدمة بعدها — فتبقى الدفعة
        # كاملة ويصل الاختبار إلى حارس «الاعتراف مقابل فاتورة».
        invoice = self._post(self._invoice("10000"))
        advance = self._advance("10000")
        with self.assertRaises(ValueError) as ctx:
            recognize_customer_advance(advance, amount=Decimal("10000"), sales_invoice=invoice, created_by=self.user)
        self.assertIn("خصّص الدفعة", str(ctx.exception))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-10000"))

    # 9) الاعتراف بلا فاتورة يبقى قرارًا محاسبيًا (صلاحية أعلى).
    def test_unlinked_recognition_still_posts_revenue(self):
        advance = self._advance("10000")
        recognize_customer_advance(advance, amount=Decimal("3000"), created_by=self.user, allow_unlinked=True)
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-7000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-3000"))

    # 10) الرد الجزئي: 2,000 من مقدم 10,000 ويبقى 8,000 التزامًا.
    def test_partial_refund_keeps_remaining_liability(self):
        advance = self._advance("10000")
        refund = refund_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(refund.amount, Decimal("2000"))
        self.assertEqual(advance.refunded_amount, Decimal("2000"))
        self.assertEqual(advance.remaining_amount, Decimal("8000"))
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_REFUNDED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-8000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("18000"))
        # السقف = الرصيد غير المستهلك.
        with self.assertRaises(ValueError):
            refund_customer_advance(advance, amount=Decimal("8001"), created_by=self.user)

    # 11) عكس الرد يعيد الالتزام ويسترد النقد.
    def test_refund_reversal_restores_liability(self):
        advance = self._advance("10000")
        refund = refund_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        reverse_customer_advance_refund(refund, created_by=self.user)
        advance.refresh_from_db()
        refund.refresh_from_db()
        self.assertTrue(refund.reversed)
        self.assertEqual(advance.refunded_amount, Decimal("0"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("20000"))

    # 12) عكس الدفعة نفسها ممنوع ما دام عليها تخصيص قائم.
    def test_advance_reversal_blocked_while_allocated(self):
        advance = self._advance("10000")
        self._post(self._invoice("10000"))
        with self.assertRaises(ValueError) as ctx:
            reverse_customer_advance(advance, created_by=self.user)
        self.assertIn("مخصصة على فواتير", str(ctx.exception))

    # 13) إيصال تحصيل لا يُخصَّص على جزء سدّده المقدم (حتى لا تُسدد الفاتورة مرتين).
    def test_receipt_cannot_allocate_advance_covered_invoice(self):
        self._advance("4000")
        invoice = self._post(self._invoice("10000"))
        with self.assertRaises(ValueError):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal("7000"),
                receipt_date=self.today,
                allocations=[{"invoice": invoice.pk, "amount": Decimal("7000")}],
                created_by=self.user,
            )

    # 14) الدفعة المؤرخة بعد الفاتورة لا تُخصَّص عليها (قاعدة تاريخ كدفعات الموردين).
    def test_advance_dated_after_invoice_is_not_consumed(self):
        # التاريخان في الماضي: حارس «لا مستند مالي بتاريخ مستقبلي»
        # (core.posting_dates.assert_not_future) يمنع بناء السيناريو بتاريخ غد،
        # والمراد واحد: مقدمة تاريخها **بعد** تاريخ الفاتورة لا تُستهلك عليها
        # (الاستهلاك التلقائي يقصر على advance_date <= invoice.invoice_date).
        invoice_day = self.today - datetime.timedelta(days=2)
        advance_day = self.today - datetime.timedelta(days=1)
        advance = self._advance("10000", day=advance_day)
        invoice = self._post(self._invoice("10000", day=invoice_day))
        advance.refresh_from_db()
        self.assertEqual(invoice.advance_allocations.count(), 0)
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))

    # 15) كشف الحساب يطابق الأستاذ بعد التخصيص: ذمة 1100 وقسم 2140.
    def test_customer_statement_reconciles_after_allocation(self):
        self._advance("10000")
        self._post(self._invoice("10000"))
        stmt = partner_statement(
            self.company, "customer", self.customer, self.today - datetime.timedelta(days=1), self.today
        )
        self.assertEqual(stmt["closing_balance"], "0.00")
        self.assertEqual(Decimal(stmt["closing_balance"]), gl_balance(self.company, "1100"))
        self.assertEqual(Decimal(stmt["advance_closing_balance"]), -gl_balance(self.company, "2140"))
        self.assertEqual(stmt["advance_closing_balance"], "0.00")
        # سطر التخصيص ظاهر في قسمي الكشف.
        self.assertIn("تخصيص دفعة مقدمة على فاتورة", [line["doc_type"] for line in stmt["lines"]])
        self.assertIn("تخصيص دفعة مقدمة على فاتورة", [line["doc_type"] for line in stmt["advance_lines"]])

    # 17) التخصيص اليدوي يتخطى ترتيب الأقدم أولًا ويأخذ من الدفعة المحددة.
    def test_manual_allocation_ignores_fifo_order(self):
        invoice = self._post(self._invoice("4000"))
        old = self._advance("10000", day=self.today - datetime.timedelta(days=5))
        new = self._advance("10000", day=self.today - datetime.timedelta(days=1))
        allocation = allocate_customer_advance(new, invoice=invoice, amount=Decimal("3000"), created_by=self.user)
        new.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual(allocation.origin, CustomerAdvanceAllocation.Origin.MANUAL)
        self.assertEqual(new.allocated_amount, Decimal("3000"))
        self.assertEqual(old.allocated_amount, Decimal("0"))

    # 18) التخصيص اليدوي يستثني مبلغه وحده: باقي الدفعة يظل مؤهلًا
    # للاستهلاك التلقائي على الفاتورة التالية.
    def test_manual_allocation_excludes_only_its_amount_from_auto(self):
        invoice1 = self._post(self._invoice("4000"))
        manual = self._advance("10000", day=self.today - datetime.timedelta(days=5))
        allocate_customer_advance(manual, invoice=invoice1, amount=Decimal("2000"), created_by=self.user)
        other = self._advance("10000", day=self.today - datetime.timedelta(days=1))
        invoice2 = self._post(self._invoice("5000"))
        manual.refresh_from_db()
        other.refresh_from_db()
        # الأقدم أولًا: الباقي 8,000 من الدفعة اليدوية يغطي الفاتورة
        # الجديدة، فلا يمس التلقائي الدفعة الأخرى.
        self.assertEqual(manual.allocated_amount, Decimal("7000"))
        self.assertEqual(other.allocated_amount, Decimal("0"))
        self.assertEqual(invoice2.advance_allocations.get().origin, CustomerAdvanceAllocation.Origin.AUTO)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-13000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("2000"))

    # 19) عكس التخصيص اليدوي يرجع الأرقام كما كانت، والدفعة تعود
    # مؤهلة للاستهلاك التلقائي.
    def test_reverse_manual_allocation_restores_balances(self):
        invoice1 = self._post(self._invoice("4000"))
        manual = self._advance("10000", day=self.today - datetime.timedelta(days=5))
        allocation = allocate_customer_advance(manual, invoice=invoice1, amount=Decimal("2000"), created_by=self.user)
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        manual.refresh_from_db()
        self.assertEqual(manual.allocated_amount, Decimal("0"))
        self.assertEqual(manual.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-10000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("4000"))
        self._post(self._invoice("3000"))
        manual.refresh_from_db()
        self.assertEqual(manual.allocated_amount, Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("4000"))

    # 20) سجل التدقيق: من، وبأي مبلغ، وأي دفعة وأي فاتورة — للتخصيص
    # اليدوي وعكسه.
    def test_manual_allocation_and_reversal_are_audited(self):
        invoice = self._post(self._invoice("4000"))
        advance = self._advance("10000")
        allocation = allocate_customer_advance(advance, invoice=invoice, amount=Decimal("1500"), created_by=self.user)
        entry = AuditLog.objects.filter(resource_type="customer_advance", action="allocate").order_by("-id").first()
        self.assertEqual(entry.user_id, self.user.pk)
        self.assertEqual(entry.details["origin"], "MANUAL")
        self.assertEqual(Decimal(entry.details["amount"]), Decimal("1500"))
        self.assertEqual(entry.details["invoice_number"], invoice.number)
        self.assertEqual(entry.details["advance_number"], advance.number)
        reverse_customer_advance_allocation(allocation, created_by=self.user)
        entry = (
            AuditLog.objects.filter(resource_type="customer_advance", action="reverse_allocation")
            .order_by("-id")
            .first()
        )
        self.assertEqual(entry.user_id, self.user.pk)
        self.assertEqual(entry.details["origin"], "MANUAL")
        self.assertEqual(Decimal(entry.details["amount"]), Decimal("1500"))
        self.assertEqual(entry.details["invoice"], invoice.pk)
        # الاستجابة تحمل صاحب التخصيص، فالشاشة تعرض «مين خصّص».
        from retail.serializers import CustomerAdvanceSerializer

        advance.refresh_from_db()
        row = CustomerAdvanceSerializer(advance).data["allocations"][0]
        self.assertEqual(row["created_by"], self.user.pk)
        self.assertTrue(row["created_by_name"])

    # 21) مفتاح قفل التخصيص التلقائي يخرج الدفعة كلها من التلقائي.
    def test_lock_auto_allocation_keeps_advance_out_of_auto(self):
        invoice1 = self._post(self._invoice("4000"))
        advance = self._advance("100000", day=self.today - datetime.timedelta(days=3))
        allocate_customer_advance(advance, invoice=invoice1, amount=Decimal("500"), created_by=self.user)
        set_customer_advance_auto_allocation_lock(advance, locked=True, created_by=self.user)
        invoice2 = self._post(self._invoice("20000"))
        advance.refresh_from_db()
        self.assertTrue(advance.lock_auto_allocation)
        self.assertEqual(advance.allocated_amount, Decimal("500"))
        self.assertEqual(invoice2.advance_allocations.count(), 0)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("23500"))
        # فتح القفل يعيدها مؤهلة للفاتورة التالية.
        set_customer_advance_auto_allocation_lock(advance, locked=False, created_by=self.user)
        invoice3 = self._post(self._invoice("20000"))
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("20500"))
        self.assertEqual(invoice3.advance_allocations.get().origin, CustomerAdvanceAllocation.Origin.AUTO)

    # 22) نفس الحالة بلا قفل: التلقائي يأخذ من الباقي بعد التخصيص اليدوي.
    def test_unlocked_advance_stays_eligible_after_manual_allocation(self):
        invoice1 = self._post(self._invoice("4000"))
        advance = self._advance("100000", day=self.today - datetime.timedelta(days=3))
        allocate_customer_advance(advance, invoice=invoice1, amount=Decimal("500"), created_by=self.user)
        self._post(self._invoice("20000"))
        advance.refresh_from_db()
        self.assertEqual(advance.allocated_amount, Decimal("20500"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-79500"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("3500"))

    # 23) قفل/فتح المفتاح مسجّل في سجل التدقيق بمن فعله وحالته.
    def test_auto_allocation_lock_is_audited(self):
        advance = self._advance("10000")
        set_customer_advance_auto_allocation_lock(advance, locked=True, created_by=self.user)
        entry = (
            AuditLog.objects.filter(resource_type="customer_advance", action="lock_auto_allocation")
            .order_by("-id")
            .first()
        )
        self.assertEqual(entry.user_id, self.user.pk)
        self.assertTrue(entry.details["locked"])
        self.assertEqual(entry.details["advance_number"], advance.number)
        set_customer_advance_auto_allocation_lock(advance, locked=False, created_by=self.user)
        entry = (
            AuditLog.objects.filter(resource_type="customer_advance", action="unlock_auto_allocation")
            .order_by("-id")
            .first()
        )
        self.assertEqual(entry.user_id, self.user.pk)
        self.assertFalse(entry.details["locked"])

    # 24) فاتورة أجنبية: القيد يحمل المبلغ الأجنبي وسعر الصرف، والذمة
    # الأجنبية تنقص بالمقدار المسدد، وإعادة التقييم على المتبقي وحده.
    def test_fx_invoice_allocation_settles_foreign_balance(self):
        usd = get_or_create_currency("USD")
        advance = self._advance("20000")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=usd,
            exchange_rate=Decimal("50"),
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        self._post(invoice)
        invoice.refresh_from_db()
        advance.refresh_from_db()
        allocation = invoice.advance_allocations.get()
        self.assertEqual(allocation.amount, Decimal("20000"))
        self.assertEqual(allocation.settled_fc, Decimal("400"))
        self.assertEqual(advance.status, CustomerAdvance.Status.ALLOCATED)
        # بالجنيه: 50,000 − 20,000 = 30,000. وبالأجنبي: 1,000 − 400 = 600.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("30000"))
        fc_lines = JournalLine.objects.filter(entry__company=self.company, account__code="1100")
        fc_balance = sum((line.debit_fc - line.credit_fc for line in fc_lines), Decimal("0"))
        self.assertEqual(fc_balance, Decimal("600"))
        # إعادة التقييم على المتبقي (600$) لا على الفاتورة كلها.
        ExchangeRate.objects.create(company=self.company, currency=usd, rate_date=self.today, rate=Decimal("55"))
        preview = invoice_revaluation_preview(self.company, usd, self.today)
        row = next(item for item in preview["details"] if item["invoice_id"] == invoice.pk)
        self.assertEqual(Decimal(row["remaining_fc"]), Decimal("600"))
        self.assertEqual(Decimal(row["remaining_base_original"]), Decimal("30000"))
        # 600 × 55 = 33,000 مقابل قيمة دفترية 30,000 → فرق 3,000.
        self.assertEqual(Decimal(row["difference"]), Decimal("3000"))

    # 16) فاتورة نقدية لا تُخصَّص عليها الدفعة المقدمة (محصّلة أصلًا).
    def test_cash_invoice_is_not_allocated(self):
        advance = self._advance("10000")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("20"), unit_price=Decimal("500"), tax_rate=Decimal("0")
        )
        self._post(invoice)
        advance.refresh_from_db()
        self.assertEqual(invoice.advance_allocations.count(), 0)
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
