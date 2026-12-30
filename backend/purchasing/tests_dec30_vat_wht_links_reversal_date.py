"""٣٠ ديسمبر — ربط ضريبة المدخلات والخصم من المنبع، وتاريخ عكس واحد.

العيبان (تقرير مراجعة ٢٩/١٢):
1) `post_purchase_invoice` و`post_purchase_return` وترحيل فاتورة الأصل
   كانت تُقيّد ضريبة المدخلات على 2100 والخصم من المنبع على 2130 بكود
   محفور، رغم وجود `input_vat_account` و`withholding_tax_account` في
   إعدادات المحاسبة. شركة تربط ضريبتها على حساب آخر كانت ضريبتها تذهب
   إلى 2100 فتظهر في الإقرار على غير حسابها وتترك المربوط صفرًا.
2) عكس فاتورة الشراء كان يعكس القيد بتاريخ العكس ويسحب المخزون بتاريخ
   اليوم (`clock_today()`) — تاريخان لحركة واحدة، فينفصل دفتر المخزون
   عن 1200 في الفترة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import effective_journal_lines
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import apply_invoice_currency_totals, post_purchase_invoice, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, StockMovement


def gl(company, code):
    """رصيد حساب (مدين - دائن) من القيود الفعّالة."""
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class VatAndWhtLinkTests(TestCase):
    """الربط أولًا، والكود القياسي سقوط أخير — على مسار الترحيل الحقيقي."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد ربط", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            sku="D30-LINK",
            name="صنف ربط",
            cost_method="AVG",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        # حسابان حرّان (غير موجودين في الدليل الافتراضي) للربط عليهما.
        cls.vat_link = ChartOfAccount.objects.create(
            company=cls.company,
            code="2191",
            name_ar="ضريبة مدخلات مربوطة",
            kind=ChartOfAccount.Kind.ASSET,
        )
        cls.wht_link = ChartOfAccount.objects.create(
            company=cls.company,
            code="2192",
            name_ar="خصم منبع مربوط",
            kind=ChartOfAccount.Kind.LIABILITY,
        )

    def _invoice(self, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
            wht_rate=Decimal("1"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        return invoice

    def _link(self, vat=None, wht=None):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = vat
        settings_row.withholding_tax_account = wht
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

    def test_linked_accounts_are_used_when_configured(self):
        """١٠×١٠٠ + ١٤٪ = ١١٤٠، وخصم منبع ١٪ = ١٠ — على الحسابين المربوطين."""
        self._link(vat=self.vat_link, wht=self.wht_link)
        invoice = self._invoice("PI-D30-LINK")
        post_purchase_invoice(invoice, user=self.user)

        entry = JournalEntry.objects.get(
            company=self.company, source_type="purchase_invoice", source_id=str(invoice.pk)
        )
        rows = {line.account.code: (line.debit - line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(
            sum((line.debit for line in entry.lines.all()), Decimal("0")),
            sum((line.credit for line in entry.lines.all()), Decimal("0")),
            f"القيد غير متوازن — rows={rows}",
        )

        self.assertEqual(rows.get("2191"), Decimal("140.00"), f"ضريبة المدخلات على الربط — rows={rows}")
        self.assertEqual(rows.get("2192"), Decimal("-10.00"), f"خصم المنبع على الربط — rows={rows}")
        self.assertEqual(
            rows.get("2100", Decimal("0")) + rows.get("2130", Decimal("0")),
            Decimal("0.00"),
            f"لا شيء على الأكواد المحفورة — rows={rows}",
        )
        self.assertEqual(gl(self.company, "2191"), Decimal("140.00"))
        self.assertEqual(gl(self.company, "2192"), Decimal("-10.00"))

    def test_standard_codes_remain_the_fallback_without_a_link(self):
        """بلا ربط: 2100 و2130 كما كانا."""
        self._link(vat=None, wht=None)
        invoice = self._invoice("PI-D30-FALLBACK")
        post_purchase_invoice(invoice, user=self.user)

        entry = JournalEntry.objects.get(
            company=self.company, source_type="purchase_invoice", source_id=str(invoice.pk)
        )
        rows = {line.account.code: (line.debit - line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(rows.get("2100"), Decimal("140.00"), f"rows={rows}")
        self.assertEqual(rows.get("2130"), Decimal("-10.00"), f"rows={rows}")


class InvoiceReversalDateTests(TestCase):
    """عكس الفاتورة: تاريخ واحد للقيد وسحب المخزون."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد عكس", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            sku="D30-REV",
            name="صنف عكس",
            cost_method="AVG",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )

    def _posted_invoice(self, invoice_date, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=invoice_date,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        apply_invoice_currency_totals(invoice)
        invoice.save()
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_stock_reversal_uses_the_reversal_date(self):
        """عكس بتاريخ صريح: قيد العكس وسحب المخزون في نفس اليوم."""
        invoice = self._posted_invoice(self.today - datetime.timedelta(days=5), "PI-D30-REV-1")
        reversal_day = self.today - datetime.timedelta(days=2)
        reverse_purchase_invoice(invoice, user=self.user, entry_date=reversal_day)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        reversal_entry = JournalEntry.objects.get(reversal_of=invoice.journal_entry)
        self.assertEqual(reversal_entry.entry_date, reversal_day, "قيد العكس على تاريخ العكس")
        movement = StockMovement.objects.get(
            company=self.company,
            source_type="purchase_invoice_line",
            source_id=str(invoice.lines.get().pk),
            quantity__lt=0,
        )
        self.assertEqual(movement.movement_date, reversal_day, "سحب المخزون بنفس تاريخ قيد العكس")

    def test_reversal_without_an_explicit_date_uses_today(self):
        """بلا تاريخ صريح: اليوم للقيد والمخزون معًا (لا None للمخزون)."""
        invoice = self._posted_invoice(self.today - datetime.timedelta(days=3), "PI-D30-REV-2")
        reverse_purchase_invoice(invoice, user=self.user)

        reversal_entry = JournalEntry.objects.get(reversal_of=invoice.journal_entry)
        self.assertEqual(reversal_entry.entry_date, self.today)
        movement = StockMovement.objects.get(
            company=self.company,
            source_type="purchase_invoice_line",
            source_id=str(invoice.lines.get().pk),
            quantity__lt=0,
        )
        self.assertEqual(movement.movement_date, self.today)
