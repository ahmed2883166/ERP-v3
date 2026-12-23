"""بند ١٤ (جرد ٢٣ ديسمبر) — فرق العملة على الجزء المرتجع من فاتورة شراء.

إعادة تقييم الذمة تُرحَّل غير محققة على 4720/5720. عند ارتجاع جزء من
الفاتورة تُخفَّض الذمة بقيمتها الدفترية، فنصيب إعادة التقييم من الجزء
المرتجع يجب أن يُردّ من 4720/5720 معه. كان الفرق كله يُرحَّل محققًا على
4710/5710، فيبقى نصيب الجزء المرتجع معلّقًا في 4720/5720 للأبد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from currency.tests import make_company
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return
from retail.models import Product


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ReturnFxRevalShareTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.usd = get_or_create_currency("USD")
        cls.today = datetime.date.today() - datetime.timedelta(days=2)
        cls.next_day = cls.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=cls.company, currency=cls.usd, rate_date=cls.today, rate=Decimal("40"))
        ExchangeRate.objects.create(company=cls.company, currency=cls.usd, rate_date=cls.next_day, rate=Decimal("42"))
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="D23-FX-PR",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="FIFO",
        )

    def _invoice_200_usd(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-D23-FX",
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

    def _return(self, invoice, line, quantity, number="PR-D23-FX"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=number,
            return_date=self.next_day,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def test_returned_portion_revaluation_share_is_cleared_from_5720(self):
        """٢٠٠$ @40 → إعادة تقييم @42 (خسارة غير محققة ٤٠٠ في 5720) →
        مرتجع ١٠٠$: نصيبه من إعادة التقييم ٢٠٠ يُردّ من 5720، فيبقى ٢٠٠
        للجزء غير المرتجع فقط، ولا شيء على 5710 المحقق."""
        invoice, line = self._invoice_200_usd()
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "5720"), Decimal("400"))

        self._return(invoice, line, 100)

        self.assertEqual(gl(self.company, "5720"), Decimal("200"))
        self.assertEqual(gl(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-4200"))

    def test_full_return_clears_the_whole_revaluation(self):
        """مرتجع لكامل الفاتورة بعد إعادة التقييم: 5720 يُقفل تمامًا."""
        invoice, line = self._invoice_200_usd()
        revalue_open_invoices(self.company, self.usd, self.next_day, user=self.user)
        self.assertEqual(gl(self.company, "5720"), Decimal("400"))

        self._return(invoice, line, 200, number="PR-D23-FX-FULL")

        self.assertEqual(gl(self.company, "5720"), Decimal("0"))
        self.assertEqual(gl(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))

    def test_return_without_revaluation_leaves_the_unrealized_accounts_alone(self):
        """بلا إعادة تقييم لا نصيب غير محقق، فلا يلمس المرتجع 4720/5720."""
        invoice, line = self._invoice_200_usd()
        self._return(invoice, line, 100)

        self.assertEqual(gl(self.company, "5720"), Decimal("0"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0"))
        self.assertEqual(gl(self.company, "5710"), Decimal("0"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-4000"))
