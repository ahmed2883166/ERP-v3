"""ضريبة المخرجات على الزائد من إيصال التحصيل (قرار ٢٦ كانون الأول ٢٠٢٦).

الزائد عن المستحق «أداء ثمن» لتوريد قادم، فتستحق ضريبته يوم القبض كما في
سلفة شاشة الدفعات المقدمة (قانون ٦٧/٢٠١٦ م.١ و م.٥، ولائحة ٦٦/٢٠١٧ م.١٠/١).
قبل هذا التعديل كان الزائد يُرحَّل كاملًا إلى 2140 بلا ضريبة، والضريبة تظهر
متأخرة مع الفاتورة أو لا تظهر إطلاقًا، فيخرج إقرار شهر القبض ناقصًا.

الترحيل: مدين الخزينة/البنك بالإجمالي (قيد الإيصال نفسه)، ثم إعادة تصنيف
الزائد: مدين 1100 بالإجمالي، دائن 2140 بالصافي، دائن 2100 بفرق الضريبة.
والمسدَّد على الفواتير يُخصم أولًا، فلا تُحتسب ضريبة الفاتورة مرتين.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from core.models import Currency
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from currency.models import ExchangeRate
from retail.models import CustomerAdvance, Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    allocate_customer_advance,
    create_customer_advance,
    create_customer_receipt,
    post_sales_invoice,
    receipt_advance_tax_rate,
    record_customer_advance_from_receipt,
    reverse_customer_receipt,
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


class ReceiptExcessVatTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل إيصال بضريبة", opening_balance=Decimal("0")
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف إيصال",
            sku="RCPT-VAT-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("100"),
            created_by=cls.user,
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق الإيصالات",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("50000"),
        )
        cls.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")

    def setUp(self):
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()

    # ------------------------------------------------------------------ أدوات
    def _invoice(self, subtotal="1000", rate="14", qty="20", day=None, customer=None):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer or self.customer,
            invoice_date=day or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        unit = Decimal(subtotal) / Decimal(qty)
        invoice.lines.create(product=self.product, quantity=Decimal(qty), unit_price=unit, tax_rate=Decimal(rate))
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _receipt(self, amount, **extra):
        row = {
            "company": self.company,
            "branch": self.branch,
            "customer": self.customer,
            "treasury_account": self.cash,
            "receipt_date": self.today,
            "created_by": self.user,
        }
        row.update(extra)
        return create_customer_receipt(amount=Decimal(amount), **row)

    def _advance(self, receipt):
        return CustomerAdvance.objects.filter(company=self.company, source_receipt=receipt).first()

    # ------------------------------------------- ١) الزائد بضريبة نسبة الفاتورة
    def test_excess_over_a_taxed_invoice_carries_output_tax(self):
        invoice = self._invoice("1000", "14")  # الإجمالي 1,140 وضريبته 140
        self.assertEqual(invoice.total, Decimal("1140.00"))

        receipt = self._receipt("1340")  # الزائد 200
        advance = self._advance(receipt)

        self.assertIsNotNone(advance, "الزائد لم يُرحَّل دفعة مقدمة")
        self.assertEqual(advance.amount, Decimal("200.00"))
        # 200 × 14 ÷ 114 = 24.56
        self.assertEqual(advance.tax_rate, Decimal("14.00"))
        self.assertEqual(advance.tax_amount, Decimal("24.56"))
        self.assertEqual(advance.net_amount, Decimal("175.44"))

        # 1100 مُقفل تمامًا: 1,140 ذمة − 1,340 قبض + 200 إعادة تصنيف.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-175.44"))
        # 2100: ضريبة الفاتورة 140 + ضريبة الزائد 24.56.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-164.56"))
        # النقد كله دخل الخزينة في قيد الإيصال وحده (1,340 — الرصيد الافتتاحي
        # ليس سطر قيد، فلا يظهر في الدفتر).
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("1340.00"))

    # --------------------------------------------- ٢) إيصال مطابق: لا سلفة ولا ضريبة
    def test_receipt_matching_the_invoice_creates_no_advance(self):
        self._invoice("1000", "14")
        receipt = self._receipt("1140")

        self.assertIsNone(self._advance(receipt))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))

    # --------------------------------------------- ٣) إيصال أقل: لا سلفة ولا ضريبة
    def test_receipt_below_the_invoice_creates_no_advance(self):
        self._invoice("1000", "14")
        receipt = self._receipt("500")

        self.assertIsNone(self._advance(receipt))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("640.00"))

    # ------------------------------------------ ٤) النسبة المرسلة تتغلب على الفاتورة
    def test_explicit_tax_rate_overrides_the_invoice_rate(self):
        self._invoice("1000", "14")
        receipt = self._receipt("1340", tax_rate=Decimal("5"))
        advance = self._advance(receipt)

        # 200 × 5 ÷ 105 = 9.52
        self.assertEqual(advance.tax_rate, Decimal("5.00"))
        self.assertEqual(advance.tax_amount, Decimal("9.52"))
        self.assertEqual(advance.net_amount, Decimal("190.48"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-149.52"))

    # ------------------------------------------------------- ٥) إيصال بعملة أجنبية
    def test_foreign_currency_receipt_taxes_the_base_excess(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل دولار إيصال", opening_balance=Decimal("0")
        )
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount_fc=Decimal("100"),
            currency=self.usd,
            exchange_rate=Decimal("31"),
            receipt_date=self.today,
            created_by=self.user,
            tax_rate=Decimal("14"),
        )
        advance = self._advance(receipt)

        self.assertEqual(receipt.amount, Decimal("3100.00"))
        self.assertEqual(advance.amount, Decimal("3100.00"))
        # الضريبة على المبلغ الأساسي: 3,100 × 14 ÷ 114 = 380.70
        self.assertEqual(advance.tax_amount, Decimal("380.70"))
        self.assertEqual(advance.net_amount, Decimal("2719.30"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-2719.30"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-380.70"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))

    # ------------------------- ٦) عميل بلا فواتير وبلا نسبة: لا نستنبط نسبة من فراغ
    def test_customer_without_any_invoice_gets_no_invented_rate(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل جديد بلا فواتير", opening_balance=Decimal("0")
        )
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("5000"),
            receipt_date=self.today,
            created_by=self.user,
        )
        advance = self._advance(receipt)

        self.assertEqual(advance.tax_amount, Decimal("0.00"))
        self.assertEqual(advance.net_amount, Decimal("5000.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-5000.00"))

    # --------------------- ٧) الفاتورة اللاحقة لا تضاعف الضريبة: حصة السلفة تُطفئها
    def test_later_invoice_does_not_double_count_the_advance_tax(self):
        self._invoice("1000", "14")
        receipt = self._receipt("1340")
        self.assertIsNotNone(self._advance(receipt))

        # فاتورة تستهلك السلفة: 175.44 صافي + 14% = 200.00 بالإجمالي.
        later = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        later.lines.create(
            product=self.product, quantity=Decimal("1"), unit_price=Decimal("175.44"), tax_rate=Decimal("14")
        )
        post_sales_invoice(later, created_by=self.user)

        # 140 (فاتورة ١) + 24.56 (السلفة) مرة واحدة فقط، والذمة والالتزام صفر.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-164.56"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))

    # ---------------------------------------- ٨) الإقرار يقرأ ضريبة الزائد في شهر القبض
    def test_vat_preview_includes_the_excess_tax_in_the_receipt_month(self):
        self._invoice("1000", "14")
        self._receipt("1340")
        month_start = self.today.replace(day=1)
        month_end = (month_start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        preview = vat_preview(self.company, month_start, month_end)

        rows = {row["name"]: row for row in preview["by_code"]["output"]["rows"]}
        self.assertEqual(Decimal(rows["دفعات مقدمة من العملاء"]["tax"]), Decimal("24.56"))

    # ------------------------------------------ ٩) الـAPI يقبل النسبة ويحوّلها للخدمة
    def test_api_accepts_the_tax_rate_and_returns_the_split(self):
        self._invoice("1000", "14")
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": str(self.today),
                "amount": "1340",
                "tax_rate": "14",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = CustomerAdvance.objects.get(company=self.company, source_receipt_id=resp.data["id"])
        self.assertEqual(advance.tax_amount, Decimal("24.56"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-164.56"))

    # ------------------------------------ ١٠) إعادة تشغيل الدالة لا تنشئ سلفة ثانية
    def test_replaying_the_helper_returns_the_same_advance(self):
        self._invoice("1000", "14")
        receipt = self._receipt("1340")
        advance = self._advance(receipt)

        replay = record_customer_advance_from_receipt(receipt, Decimal("200"), created_by=self.user)

        self.assertEqual(replay.pk, advance.pk)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company).count(), 1)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-175.44"))

    # ------------------------------------ ١١) عكس الإيصال يعكس ضريبة الزائد معه
    def test_reversing_the_receipt_reverses_the_advance_tax(self):
        self._invoice("1000", "14")
        receipt = self._receipt("1340")
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-164.56"))

        reverse_customer_receipt(receipt, created_by=self.user)

        # 2100 تعود إلى ضريبة الفاتورة وحدها، والالتزام يختفي، والذمة ترجع.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-140.00"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("1140.00"))

    # ------------------- ١٢) تخصيص سلفة عليها ضريبة على فاتورة بعملة أجنبية
    def test_taxed_advance_allocates_to_a_foreign_currency_invoice(self):
        """حصة الضريبة تُقيَّد بالجنيه في قيد مستقل، وقيد الأجنبي يبقى متوازنًا.

        كان التخصيص يرفض هذه الحالة («غير مدعوم بعد»). القيد الأجنبي يحمل
        الإجمالي بالأجنبي (مدين 2140 / دائن 1100)، ثم قيد بالعملة الأساسية
        ينقل حصة الضريبة من 2140 إلى 2100 — نفس الأثر الصافي للمسار المحلي.
        """
        day = self.today - datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day, rate=Decimal("31"))

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("31"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total, Decimal("3100.00"))

        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("3100"),
            advance_date=day,
            created_by=self.user,
            tax_rate=Decimal("14"),
        )
        self.assertEqual(advance.tax_amount, Decimal("380.70"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-2719.30"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-380.70"))

        allocation = allocate_customer_advance(
            advance, invoice=invoice, amount=Decimal("3100"), allocation_date=self.today, created_by=self.user
        )

        # 2140: 3,100 مدين (قيد الأجنبي) − 380.70 دائن (قيد الضريبة) = الصافي.
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0.00"))
        # 2100: ضريبة القبض 380.70 أُطفئت بحصة التخصيص، والفاتورة بلا ضريبة.
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(allocation.amount, Decimal("3100.00"))

        # قيد الأجنبي متوازن بالأجنبي، وقيد الضريبة بالعملة الأساسية وحده.
        from accounting.models import JournalEntry

        fx_entry = allocation.journal_entry
        self.assertEqual(sum(line.debit_fc for line in fx_entry.lines.all()), Decimal("100.00"))
        tax_entry = JournalEntry.objects.get(
            company=self.company, source_type="customer_advance_allocation_tax", source_id=str(allocation.pk)
        )
        # قيد الضريبة بالعملة الأساسية وحدها (post_journal افتراضه عملة الشركة).
        self.assertEqual(tax_entry.currency_id, self.company.currency_id)

        # عكس التخصيص يعكس القيدين معًا.
        from retail.services import reverse_customer_advance_allocation

        reverse_customer_advance_allocation(allocation, created_by=self.user, entry_date=self.today)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-2719.30"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("-380.70"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("3100.00"))

    # --------------------------------------- ١٣) قرار النسبة: مستقل ومقروء للاختبار
    def test_rate_resolution_order(self):
        invoice = self._invoice("1000", "14")
        # النسبة المرسلة أولًا.
        self.assertEqual(
            receipt_advance_tax_rate(self.company, self.customer, [(invoice, Decimal("100"))], explicit="5"),
            Decimal("5.00"),
        )
        # ثم نسبة الفواتير المخصصة على الإيصال.
        self.assertEqual(
            receipt_advance_tax_rate(self.company, self.customer, [(invoice, Decimal("100"))]),
            Decimal("14.00"),
        )
        # ثم آخر فاتورة مرحّلة للعميل.
        self.assertEqual(receipt_advance_tax_rate(self.company, self.customer, []), Decimal("14.00"))
