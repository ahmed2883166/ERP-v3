"""البند الحرج ١٣ — رصيد شبحي بعد مرتجع فاتورة أجنبية بين سدادين.

السيناريو: فاتورة أجنبية → إعادة تقييم → تحصيل جزئي → مرتجع → سداد
الباقي. المرتجع خرج بقيمته الدفترية، ومعها خرج نصيبه من فروق إعادة
التقييم. لكن `settled_invoice_fx` حسب القيمة الدفترية للمتبقي بلا خصم
نصيب المرتجع، فسجّل فرقًا محققًا وهميًا وترك رصيدًا على 1100 (بيع) أو
2000 (شراء) لا يقابله كشف ولا أعمار.

القاعدة: القيمة الدفترية للمتبقي = المتبقي الأصلي + الفرق التراكمي
− نصيب السداد السابق − نصيب المرتجعات السابقة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    purchase_invoice_payment_map,
    supplier_outstanding,
)
from reports.services import ap_aging, ar_aging, partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import (
    create_customer_receipt,
    post_sales_invoice,
    post_sales_return,
    sales_invoice_payment_map,
)
from treasury.models import TreasuryAccount

from .tests import make_company

DAY_0 = datetime.date(2026, 5, 4)
DAY_1 = datetime.date(2026, 5, 20)
DAY_2 = datetime.date(2026, 5, 25)


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class _FxBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        # ٥٠ سعر الفاتورة، و٥٢ سعر إعادة التقييم والسداد.
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_0, rate=Decimal("50"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("52"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("52"))
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=self.company.accounts.get(code="1000"),
            current_balance=Decimal("1000000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة تصدير",
            sku="FX-RET-SET",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            is_service=True,
        )


class FxSalesReturnSettlementTests(_FxBase):
    """بيع: فاتورة 1000$ @50 = 50,000."""

    def setUp(self):
        super().setUp()
        self.customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX-SET",
            invoice_date=DAY_0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        self.line = SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()

    def _receipt(self, cash, amount_fc, day, number="R-FX"):
        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(cash),
            receipt_date=day,
            allocations=[{"invoice": self.invoice.pk, "amount": cash, "amount_fc": amount_fc}],
            created_by=self.user,
        )

    def _return(self, quantity, day=DAY_2, number="SR-FX-SET"):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            number=number,
            return_date=day,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=self.line,
            quantity=Decimal(quantity),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        return post_sales_return(sales_return, created_by=self.user)

    def _assert_no_phantom_balance(self):
        # الدفتر والكشف والأعمار يتفقون: لا رصيد شبحي على 1100، ولا فرق
        # غير محقق متبقٍّ، ولا خسارة/ربح وهمي على 5710/5720.
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        statement = partner_statement(self.company, "customer", self.customer, DAY_0, DAY_2)
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("0"))
        self.assertEqual(Decimal(str(ar_aging(self.company, DAY_2)["net_total"])), Decimal("0"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [self.invoice], as_of_date=DAY_2)[self.invoice.pk][
                "remaining_amount"
            ],
            Decimal("0"),
        )
        self.assertEqual(gl(self.company, "4720"), Decimal("0"))
        self.assertEqual(gl(self.company, "5720"), Decimal("0"))

    def test_partial_collect_return_then_settle_rest(self):
        """السيناريو الحرفي: إعادة تقييم → تحصيل 400$ → مرتجع 300$ → سداد 300$."""
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("52000"))
        # 400$ × 52 = 20,800 نقدًا؛ القيمة الدفترية المسددة 20,800 — لا فرق.
        self._receipt("20800", "400", DAY_1)
        self.assertEqual(gl(self.company, "1100"), Decimal("31200"))
        # مرتجع 300$: قيمته الدفترية 15,600 (300 × 52)، منها 600 نصيب من
        # فروق إعادة التقييم خرجت معه.
        self._return("300")
        self.assertEqual(gl(self.company, "1100"), Decimal("15600"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-600"))
        # سداد الباقي 300$ × 52 = 15,600 = القيمة الدفترية للمتبقي بالضبط.
        self._receipt("15600", "300", DAY_2)
        self._assert_no_phantom_balance()
        # المحقق على المحصَّل فعلًا: 700$ × (52 − 50) = 1,400 ربح
        # (الـ300$ المرتجعة لم تُحصّل فلا فرق عليها).
        self.assertEqual(gl(self.company, "4710"), Decimal("-1400"))

    def test_full_collect_without_return_is_unchanged(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._receipt("52000", "1000", DAY_2)
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-2000"))
        self.assertEqual(Decimal(str(ar_aging(self.company, DAY_2)["net_total"])), Decimal("0"))

    def test_full_return_leaves_nothing(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._return("1000")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4720"), Decimal("0"))
        self.assertEqual(gl(self.company, "4000"), Decimal("0"))
        self.assertEqual(Decimal(str(ar_aging(self.company, DAY_2)["net_total"])), Decimal("0"))

    def test_partial_return_then_settle_rest(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._return("400")
        self.assertEqual(gl(self.company, "1100"), Decimal("31200"))
        self._receipt("31200", "600", DAY_2)
        self._assert_no_phantom_balance()
        # 600$ محصّلة × 2 = 1,200 ربح.
        self.assertEqual(gl(self.company, "4710"), Decimal("-1200"))


class FxPurchaseReturnSettlementTests(_FxBase):
    """شراء: فاتورة 1000$ @50 = 50,000 — نفس التسلسل على 2000."""

    def setUp(self):
        super().setUp()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد تصدير", opening_balance=0)
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-SET",
            invoice_date=DAY_0,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        self.line = PurchaseInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(self.invoice, user=self.user)
        self.invoice.refresh_from_db()

    def _pay(self, cash, amount_fc, day):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=day,
            amount=Decimal(cash),
            allocations=[{"invoice": self.invoice.pk, "amount": cash, "amount_fc": amount_fc}],
            user=self.user,
            confirm_negative_treasury=True,
        )

    def _return(self, quantity, day=DAY_2, number="PR-FX-SET"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice,
            number=number,
            return_date=day,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=self.line,
            quantity=Decimal(quantity),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        return post_purchase_return(pr, user=self.user)

    def _assert_no_phantom_balance(self):
        # البند ١٣: الذمة والمستحق. تصنيف فرق المرتجع بين غير المحقق
        # والمحقق على 5720/4710 بندٌ مستقل (البند ١٤).
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        # جانب الشراء كان بيتأكد من الدفتر والمستحق فقط: الكشف والأعمار
        # كانوا ممكن يفضلوا على رصيد شبحي والدفتر صفر — وهو بالظبط اللي
        # البند عايز يمنعه. الثلاثة لازم يتفقوا.
        statement = partner_statement(self.company, "supplier", self.supplier, DAY_0, DAY_2)
        self.assertEqual(Decimal(str(statement["closing_balance"])), Decimal("0"))
        self.assertEqual(Decimal(str(ap_aging(self.company, DAY_2)["net_total"])), Decimal("0"))
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [self.invoice], as_of_date=DAY_2)[self.invoice.pk][
                "remaining_amount"
            ],
            Decimal("0"),
        )

    def test_partial_pay_return_then_pay_rest(self):
        """إعادة تقييم → سداد 400$ → مرتجع 300$ → سداد 300$."""
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-52000"))
        self._pay("20800", "400", DAY_1)
        self.assertEqual(gl(self.company, "2000"), Decimal("-31200"))
        self._return("300")
        self.assertEqual(gl(self.company, "2000"), Decimal("-15600"))
        self._pay("15600", "300", DAY_2)
        self._assert_no_phantom_balance()
        # صافي خسارة الفرق على المسدد فعلًا: 700$ × (52 − 50) = 1,400.
        self.assertEqual(
            gl(self.company, "5710") + gl(self.company, "5720") + gl(self.company, "4710"), Decimal("1400")
        )

    def test_full_pay_without_return_is_unchanged(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._pay("52000", "1000", DAY_2)
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        self.assertEqual(gl(self.company, "5720"), Decimal("0"))
        self.assertEqual(gl(self.company, "5710"), Decimal("2000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_full_return_leaves_nothing(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._return("1000")
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_partial_return_then_pay_rest(self):
        revalue_open_invoices(self.company, self.usd, DAY_1, user=self.user)
        self._return("400")
        self.assertEqual(gl(self.company, "2000"), Decimal("-31200"))
        self._pay("31200", "600", DAY_2)
        self._assert_no_phantom_balance()
        # صافي خسارة الفرق على المسدد فعلًا: 600$ × (52 − 50) = 1,200.
        self.assertEqual(
            gl(self.company, "5710") + gl(self.company, "5720") + gl(self.company, "4710"), Decimal("1200")
        )
