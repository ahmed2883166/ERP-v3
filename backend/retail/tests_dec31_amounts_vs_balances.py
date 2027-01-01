"""المبالغ مقابل الأرصدة في الدفعات المقدمة — فئة العيوب (٢).

العيب (٣١ ديسمبر): `allocated_amount` يُسجَّل **إجماليًا شاملًا الضريبة**،
ورصيد الالتزام في ٢١٤٠ **صافٍ**. فكان `advance_refundable` يطرح مبلغًا
إجماليًا من رصيد صافٍ، فتُخصم ضريبة الدفعة مرتين ويقلّ سقف الرد:

  دفعة ١٬١٤٠ شاملة ضريبة ١٤٠ ← صافي ٢١٤٠ = ١٬٠٠٠
  تخصيص ٥٧٠ إجماليًا ← ٢١٤٠ نقص ٥٠٠، والمتبقي الصافي ٥٠٠
  السقف الصحيح للرد = ٥٧٠ إجماليًا؛ الحساب المعيب يعطي ٤٩٠٫٢٠.

الاختبار يثبت: السقف = الرصيد الإجمالي المتبقي الحقيقي، والتخصيص الزائد
مرفوض، والاعتراف + التخصيص + الرد معًا يتركون ٢١٤٠ صفرًا — بحالة ضريبة
وبحالة بلا ضريبة.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from accounting.services import get_account
from core.services import create_fiscal_year
from partners.models import Customer
from retail.services import allocate_customer_advance, create_customer_advance, refund_customer_advance
from retail.tests import make_company
from treasury.models import TreasuryAccount

from django.test import TestCase


class AdvanceAmountVsBalanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        for year in (2025, 2026):
            try:
                create_fiscal_year(cls.company, year)
            except Exception:  # noqa: BLE001 — سنة موجودة
                pass
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك المقدمات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل مقدمات")

    def _advance(self, amount, tax_rate, date=datetime.date(2026, 12, 1)):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal(amount),
            advance_date=date,
            created_by=self.user,
            tax_rate=Decimal(tax_rate),
        )

    def _invoice(self, total, date=datetime.date(2026, 12, 5)):
        from retail.models import Product, SalesInvoice, SalesInvoiceLine

        product = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku=f"S-{total}",
            purchase_price=Decimal("0"),
            sale_price=Decimal(total),
            tax_rate=Decimal("0"),
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=date,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal(total),
            tax_total=Decimal("0"),
            total=Decimal(total),
            status=SalesInvoice.Status.POSTED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("1"),
            unit_price=Decimal(total),
            tax_rate=Decimal("0"),
            line_total=Decimal(total),
        )
        return invoice

    def _balance_2140(self):
        total = Decimal("0")
        for entry in JournalEntry.objects.filter(company=self.company, status=JournalEntry.Status.POSTED):
            for line in entry.lines.filter(account__code="2140"):
                total += (line.credit or Decimal("0")) - (line.debit or Decimal("0"))
        return total

    def test_refund_cap_is_the_remaining_gross_balance_with_tax(self):
        """١٬١٤٠ شاملة ١٤٠ ضريبة، تخصيص ٥٧٠ ← السقف ٥٧٠ لا ٤٩٠٫٢٠."""
        advance = self._advance("1140", "14")
        self.assertEqual(advance.tax_amount, Decimal("140.00"))
        invoice = self._invoice("2000")
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("570"), created_by=self.user)
        advance.refresh_from_db()
        from retail.services import advance_refundable

        self.assertEqual(advance_refundable(advance), Decimal("570.00"))

    def test_over_allocation_beyond_the_remaining_advance_is_refused(self):
        """بعد تخصيص ٥٧٠ لا يُقبل تخصيص ٦٠٠ — المتبقي ٥٧٠ إجماليًا."""
        advance = self._advance("1140", "14")
        invoice = self._invoice("5000")
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("570"), created_by=self.user)
        with self.assertRaises(ValueError):
            allocate_customer_advance(advance, invoice=invoice, amount=Decimal("600"), created_by=self.user)

    def test_allocation_then_refund_leaves_2140_at_zero_with_tax(self):
        """تخصيص ٥٧٠ + رد ٥٧٠ = استهلاك كامل الصافي ١٬٠٠٠ ← ٢١٤٠ صفر."""
        advance = self._advance("1140", "14")
        invoice = self._invoice("2000")
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("570"), created_by=self.user)
        advance.refresh_from_db()
        refund_customer_advance(
            advance,
            amount=Decimal("570"),
            refund_date=datetime.date(2026, 12, 20),
            treasury_account=self.bank,
            created_by=self.user,
        )
        self.assertEqual(self._balance_2140(), Decimal("0.00"))

    def test_refund_without_tax_leaves_2140_at_zero(self):
        """بلا ضريبة: مقدم ١٬٠٠٠، تخصيص ٤٠٠، السقف ٦٠٠، رد ٦٠٠ ← ٢١٤٠ صفر."""
        advance = self._advance("1000", "0")
        invoice = self._invoice("2000")
        allocate_customer_advance(advance, invoice=invoice, amount=Decimal("400"), created_by=self.user)
        advance.refresh_from_db()
        from retail.services import advance_refundable

        self.assertEqual(advance_refundable(advance), Decimal("600.00"))
        refund_customer_advance(
            advance,
            amount=Decimal("600"),
            refund_date=datetime.date(2026, 12, 20),
            treasury_account=self.bank,
            created_by=self.user,
        )
        self.assertEqual(self._balance_2140(), Decimal("0.00"))
