"""ضريبة المخرجات على دفعة العميل المقدمة — استحقاق عند القبض لا عند الفاتورة.

قانون ضريبة القيمة المضافة ٦٧/٢٠١٦: م.١ تعد بيعًا «أداء ثمن السلعة أو مقابل
الخدمة سواء كان كله أو بعضه»، وم.٥ «تستحق الضريبة بتحقق واقعة بيع السلعة أو
أداء الخدمة». فقبض دفعة مقدمة واقعة استحقاق في شهر القبض.

كانت الدفعة تُقبض كاملة على 2140 بلا ضريبة، والضريبة تظهر متأخرة مع الفاتورة
(أو لا تظهر إطلاقًا إن لم تُفوتر)، فيخرج إقرار الشهر ناقصًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import CustomerAdvance, Product, SalesInvoice
from retail.services import (
    create_customer_advance,
    post_sales_invoice,
    recognize_customer_advance,
    refund_customer_advance,
    reverse_customer_advance,
)
from retail.tests import make_company
from tax.services import vat_preview
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من كل سطور القيود (الأصل + العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class CustomerAdvanceVatTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مقدم", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="ADV-VAT-1",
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

    def _invoice(self, subtotal="1000", rate="14", day=None, qty="20"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        unit = Decimal(subtotal) / Decimal(qty)
        invoice.lines.create(product=self.product, quantity=Decimal(qty), unit_price=unit, tax_rate=Decimal(rate))
        return invoice

    # ١) القبض نفسه يولّد ضريبة المخرجات في تاريخ القبض.
    def test_receipt_accrues_output_tax_on_receipt_date(self):
        advance = self._advance("1140", "14")
        self.assertEqual(advance.tax_amount, Decimal("140.00"))
        self.assertEqual(advance.net_amount, Decimal("1000.00"))
        # الضريبة في 2100 بتاريخ القبض، والصافي التزامًا في 2140.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1000.00"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("1140.00"))
        entry = advance.treasury_transaction.journal_entry
        self.assertEqual(entry.entry_date, advance.advance_date)

    # ٢) الفاتورة بعد القبض لا تضاعف الضريبة، والذمة تُسَدّ بالإجمالي.
    def test_invoice_after_advance_does_not_double_output_tax(self):
        self._advance("1140", "14")
        invoice = self._invoice("1000", "14")
        post_sales_invoice(invoice, created_by=self.user)
        # 140 مرة واحدة: ضريبة القبض أُطفئت بحصة التخصيص مقابل ضريبة الفاتورة.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-1000"))
        allocation = invoice.advance_allocations.get()
        self.assertEqual(allocation.amount, Decimal("1140.00"))

    # ٣) الرد يصحّح الضريبة بتاريخه (إشعار دائن) ولا يتركها معلّقة.
    def test_refund_reverses_output_tax(self):
        advance = self._advance("1140", "14")
        refund_customer_advance(
            advance,
            amount=Decimal("1140"),
            refund_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("0"))

    # ٤) الاعتراف بالإيراد بلا فاتورة يقابل الالتزام الصافي وحده.
    def test_recognition_uses_net_liability(self):
        advance = self._advance("1140", "14")
        recognize_customer_advance(
            advance,
            amount=Decimal("1000"),
            recognition_date=self.today,
            created_by=self.user,
            allow_unlinked=True,
        )
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-1000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        # الضريبة تبقى مستحقة كما استحقت يوم القبض.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))

    # ٥) الاعتراف لا يقبل مبلغًا أكبر من الصافي، ولا نسبة ضريبة ثانية.
    def test_recognition_refuses_taxed_advance_above_net(self):
        advance = self._advance("1140", "14")
        with self.assertRaises(ValueError):
            recognize_customer_advance(
                advance,
                amount=Decimal("1140"),
                recognition_date=self.today,
                created_by=self.user,
                allow_unlinked=True,
            )
        with self.assertRaises(ValueError):
            recognize_customer_advance(
                advance,
                amount=Decimal("1000"),
                recognition_date=self.today,
                created_by=self.user,
                allow_unlinked=True,
                tax_rate=Decimal("14"),
            )

    # ٦) عكس الدفعة يعكس الضريبة معها (قيد القبض واحد).
    def test_reversing_advance_reverses_its_tax(self):
        advance = self._advance("1140", "14")
        reverse_customer_advance(advance, created_by=self.user)
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))

    # ٧) بلا نسبة: السلوك القديم كما هو (لا ضريبة على القبض).
    def test_zero_rate_keeps_old_behaviour(self):
        advance = self._advance("1000", "0")
        self.assertEqual(advance.tax_amount, Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1000.00"))
        self.assertEqual(CustomerAdvance.objects.get(pk=advance.pk).status, CustomerAdvance.Status.OPEN)

    # ٨) الإقرار: ضريبة الدفعة تُعلن في شهر القبض، وتخرج من سطرها في شهر
    #    الفاتورة (ضريبة الفاتورة تُعلن هناك) — بلا ازدواج ولا تغيير رجعي.
    def test_vat_return_declares_advance_tax_in_receipt_month_only(self):
        jan = datetime.date(2026, 1, 5)
        feb = datetime.date(2026, 2, 5)
        self._advance("1140", "14", day=jan)
        january = vat_preview(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(january["output_tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(january["other_movements"]), Decimal("0.00"))
        rows = {row["name"]: row for row in january["by_code"]["output"]["rows"]}
        self.assertEqual(Decimal(rows["دفعات مقدمة من العملاء"]["tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(rows["دفعات مقدمة من العملاء"]["base"]), Decimal("1000.00"))

        post_sales_invoice(self._invoice("1000", "14", day=feb), created_by=self.user)
        february = vat_preview(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        # ضريبة الفاتورة 140 وسطر الدفعات −140 ⇒ مخرجات فبراير صفر، لا 140
        # ولا 280: الضريبة أُعلنت مرة واحدة في يناير. الـ140 التي تظهر في
        # إقرار فبراير رصيد يناير المرحّل (opening balance) لا ضريبة جديدة.
        self.assertEqual(Decimal(february["output_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(february["other_movements"]), Decimal("0.00"))
        feb_rows = {row["name"]: row for row in february["by_code"]["output"]["rows"]}
        self.assertEqual(Decimal(feb_rows["دفعات مقدمة من العملاء"]["tax"]), Decimal("-140.00"))

        # إقرار يناير لا يتغير بعد فاتورة فبراير.
        january_again = vat_preview(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(january_again["output_tax"]), Decimal("140.00"))

    # ٩) عكس الرد يصحّح الإقرار: حصته السالبة تعود موجبًا في شهر العكس.
    def test_reversing_refund_restores_declared_tax(self):
        from retail.services import reverse_customer_advance_refund

        feb = datetime.date(2026, 2, 5)
        advance = self._advance("1140", "14", day=datetime.date(2026, 1, 5))
        refund = refund_customer_advance(
            advance,
            amount=Decimal("500"),
            refund_date=feb,
            created_by=self.user,
        )
        february = vat_preview(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        # رد 500: حصة الضريبة 500×14÷114 = 61.40 سالبة في شهر الرد.
        self.assertEqual(Decimal(february["output_tax"]), Decimal("-61.40"))
        # تاريخ العكس صريح داخل فبراير: بلا تاريخ يُقيَّد بتاريخ اليوم، فيروح
        # التصحيح لإقرار الشهر الحالي ويبقى فبراير سالبًا — سلوك صحيح لكن
        # التست هنا يقيس شهر الرد نفسه.
        reverse_customer_advance_refund(refund, created_by=self.user, entry_date=feb)
        after = vat_preview(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        self.assertEqual(Decimal(after["output_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(after["other_movements"]), Decimal("0.00"))
        # إقرار يناير (شهر القبض) لا يتغير: 140 كما هي.
        january = vat_preview(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(Decimal(january["output_tax"]), Decimal("140.00"))

    # ١١) عكس الرد بلا تاريخ: التصحيح في شهر العكس الحالي، والرد الأصلي يبقى
    #     في شهره — لا يُمس إقرار شهر الرد رجعيًا.
    def test_reversing_refund_without_date_corrects_current_month(self):
        from retail.services import reverse_customer_advance_refund

        today = datetime.date.today()
        feb = datetime.date(2026, 2, 5)
        if (today.year, today.month) == (feb.year, feb.month):
            self.skipTest("الشهر الحالي هو شهر الرد نفسه — لا يصلح للقياس.")
        advance = self._advance("1140", "14", day=datetime.date(2026, 1, 5))
        refund = refund_customer_advance(
            advance,
            amount=Decimal("500"),
            refund_date=feb,
            created_by=self.user,
        )
        reverse_customer_advance_refund(refund, created_by=self.user)
        month_start = today.replace(day=1)
        month_end = (month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        current = vat_preview(self.company, month_start, month_end)
        self.assertEqual(Decimal(current["output_tax"]), Decimal("61.40"))
        february = vat_preview(self.company, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        self.assertEqual(Decimal(february["output_tax"]), Decimal("-61.40"))

    # ١٠) الـAPI: النسبة تُقبل وتصل للخدمة (الشاشة ترسلها الآن).
    def test_api_accepts_tax_rate_and_returns_tax_amount(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/customer-advances/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "amount": "1140",
                "advance_date": str(self.today),
                "tax_rate": "14",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["tax_amount"]), Decimal("140.00"))
        self.assertEqual(Decimal(resp.data["remaining_amount"]), Decimal("1140.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
