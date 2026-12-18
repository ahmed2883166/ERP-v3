"""مرتجع شراء أجنبي بعد سداد جزئي — هل تُحسب الذمة بالقيمة الدفترية
للمتبقي (لا بإجمالي الفاتورة + كامل إعادة التقييم)؟

السيناريو الحرفي من المهمة: فاتورة 200$ @40 = 8000، إعادة تقييم @42،
سداد 100$، ثم مرتجع 50$ من المتبقي. والمتغير: السداد قبل إعادة التقييم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from currency.tests import make_company
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from retail.models import Product
from treasury.models import TreasuryAccount


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class FcPurchaseReturnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.usd = get_or_create_currency("USD")
        cls.today = datetime.date.today()
        cls.next_day = cls.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=cls.company, currency=cls.usd, rate_date=cls.today, rate=Decimal("40"))
        ExchangeRate.objects.create(company=cls.company, currency=cls.usd, rate_date=cls.next_day, rate=Decimal("42"))
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="FX-RET-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="FIFO",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()
        self.usd.refresh_from_db()

    def _invoice_200_usd(self):
        """فاتورة شراء 200 وحدة × 1$ @40 = 8000."""
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-RET",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("200"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _pay_100_usd(self, invoice, cash, day):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=day,
            amount=Decimal(cash),
            allocations=[{"invoice": invoice.pk, "amount": str(cash), "amount_fc": "100"}],
            user=self.user,
            confirm_negative_treasury=True,
        )

    def _return_50_usd(self, invoice, line, day):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number="PR-FX-RET",
            return_date=day,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("50"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def _ap_debit(self, pr):
        lines = pr.journal_entry.lines.select_related("account")
        return sum((l.debit for l in lines if l.account.code == "2000"), Decimal("0"))

    def test_revalue_then_pay_then_return_uses_remaining_carrying(self):
        """السيناريو الحرفي: 200$ @40 → إعادة تقييم @42 (+400) → سداد 100$
        نقدًا 4200 (دفترية مسددة 4200) → المتبقي 4200 → مرتجع 50$ من
        المتبقي = 2100، فيبقى في 2000 مبلغ 2100.

        الدفعة مؤرخة «غدًا» لترتيب السيناريو بعد إعادة التقييم، فاليوم
        المثبَّت في الاختبار غدٌ أيضًا — وإلا رفض حارس التاريخ المستقبلي
        دفعةً مؤرخة بعد اليوم.
        """
        with override_settings(TEST_TODAY=self.next_day):
            self._scenario_revalue_pay_return()

    def _scenario_revalue_pay_return(self):
        invoice, line = self._invoice_200_usd()
        self.assertEqual(gl(self.company, "2000"), Decimal("-8000"))
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-8400"))
        self._pay_100_usd(invoice, "4200", self.next_day)
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("4200.00"))
        pr = self._return_50_usd(invoice, line, self.next_day)
        self.assertEqual(self._ap_debit(pr), Decimal("2100.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-2100"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2100.00"))

    def test_pay_then_revalue_then_return_uses_remaining_carrying(self):
        """المتغير: سداد 100$ أولًا @40 (نقدًا 4000، بلا فرق) ثم إعادة
        تقييم المتبقي @42 (+200 على المتبقي 100$ فقط) → المتبقي 4200 →
        مرتجع 50$ = 2100 (لا 2050 = انتشار الفرق على إجمالي الفاتورة)،
        فيبقى في 2000 مبلغ 2100."""
        invoice, line = self._invoice_200_usd()
        self._pay_100_usd(invoice, "4000", self.today)
        self.assertEqual(gl(self.company, "2000"), Decimal("-4000"))
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("4200.00"))
        pr = self._return_50_usd(invoice, line, self.next_day)
        self.assertEqual(self._ap_debit(pr), Decimal("2100.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-2100"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2100.00"))
