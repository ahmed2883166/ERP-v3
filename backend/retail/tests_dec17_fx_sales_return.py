"""مرتجع فاتورة بيع بعملة أجنبية آجلة (بند ١/١٣).

المرتجع بعملة الفاتورة وبسعر صرفها، و1100 يتحرك بالقيمة الدفترية: نصيب
المرتجع من فروق إعادة التقييم المتراكمة يخرج معه إلى 4720/5720، فلا
تنفصل الذمة الفرعية عن الدليل ولا يتكرر الفرق في إعادة التقييم التالية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import invoice_revaluation_preview, revalue_open_invoices, sales_invoice_carrying
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceAdjustment,
    SalesInvoiceAdjustmentItem,
    SalesInvoiceLine,
    SalesReturn,
    SalesReturnLine,
)
from retail.services import (
    invoice_remaining_for_allocation,
    post_sales_invoice,
    post_sales_return,
    reverse_sales_return,
)

DAY_1 = datetime.date(2026, 5, 4)
DAY_2 = datetime.date(2026, 5, 31)
DAY_MID = datetime.date(2026, 5, 20)
DAY_3 = datetime.date(2026, 6, 10)


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ForeignCurrencySalesReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("50"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("60"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_3, rate=Decimal("60"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="بضاعة تصدير",
            sku="EXP-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX",
            invoice_date=DAY_1,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        self.invoice_line = SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()

    def _return(self, quantity, number, day=DAY_3, *, link_header=True):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice if link_header else None,
            number=number,
            return_date=day,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=self.invoice_line,
            quantity=Decimal(quantity),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        return post_sales_return(sales_return, created_by=self.user)

    def test_foreign_return_can_infer_invoice_from_the_line(self):
        sales_return = self._return("400", "SR-FX-LINE", day=DAY_MID, link_header=False)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("30000.00"))
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.sales_invoice_id, self.invoice.pk)
        self.assertEqual(sales_return.total, Decimal("20000.00"))
        self.assertEqual(sales_return.total_fc, Decimal("400.00"))
        reverse_sales_return(sales_return, created_by=self.user)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("50000.00"))

    def test_full_return_uses_the_rate_on_the_original_journal(self):
        # سجل تحويل لاحق لا يغير القيد، وحتى لو انجرف حقل الفاتورة من
        # استيراد قديم، لا يجوز للمرتجع أن يعيد تسعير البيع الفعلي.
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_MID, rate=Decimal("62"))
        SalesInvoice.objects.filter(pk=self.invoice.pk).update(exchange_rate=Decimal("62"))
        sales_return = self._return("1000", "SR-FX-POSTED-RATE", day=DAY_MID, link_header=False)
        sales_return.refresh_from_db()
        self.assertEqual(
            (sales_return.total, sales_return.exchange_rate, gl_balance(self.company, "1100")),
            (Decimal("50000.00"), Decimal("50"), Decimal("0.00")),
        )
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "5720"), Decimal("0.00"))

    def test_invoice_is_booked_at_the_invoice_rate(self):
        self.assertEqual(self.invoice.total_fc, Decimal("1000.00"))
        self.assertEqual(self.invoice.total, Decimal("50000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("50000.00"))

    def test_return_after_revaluation_moves_only_its_share(self):
        revalue_open_invoices(self.company, self.usd, DAY_2, user=self.user)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("60000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-10000.00"))

        sales_return = self._return("400", "SR-FX-1")

        # الأساس الأصلي 400 × 50 = 20,000، والقيمة الدفترية نقصت 24,000،
        # فنصيب المرتجع من الفرق 4,000 يخرج من 4720 معه.
        self.assertEqual(sales_return.total_fc, Decimal("400.00"))
        self.assertEqual(sales_return.total, Decimal("20000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("36000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-6000.00"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-30000.00"))

        # إعادة تقييم بنفس السعر بعد المرتجع: لا فرق متبقٍّ للفاتورة.
        preview = invoice_revaluation_preview(self.company, self.usd, DAY_3, branch=self.branch)
        rows = [row for row in preview["details"] if row["invoice_id"] == self.invoice.pk]
        self.assertEqual([row["difference"] for row in rows], ["0.00"])
        self.assertEqual(preview["invoices_with_difference"], 0)

    def test_return_before_revaluation_then_revaluation_catches_the_remainder(self):
        self._return("400", "SR-FX-2", day=DAY_MID)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("30000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("0"))

        revalue_open_invoices(self.company, self.usd, DAY_2, user=self.user)

        # 600 دولار متبقية بسعر 60 = 36,000 مقابل قيمة دفترية 30,000.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("36000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-6000.00"))

    def test_two_partial_returns_leave_no_residual_difference(self):
        revalue_open_invoices(self.company, self.usd, DAY_2, user=self.user)
        self._return("400", "SR-FX-3")
        self._return("600", "SR-FX-4")

        # الفاتورة رجعت كلها: 1100 صفر، والربح غير المحقق صفر.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))

    def test_cash_foreign_invoice_return_is_still_refused(self):
        cash_invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX-CASH",
            invoice_date=DAY_1,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        cash_line = SalesInvoiceLine.objects.create(
            invoice=cash_invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=cash_invoice,
            number="SR-FX-CASH",
            return_date=DAY_3,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=cash_line,
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "المرتجعات الأجنبية النقدية"):
            post_sales_return(sales_return, created_by=self.user)

    def test_reversing_the_return_restores_the_ledger_exactly(self):
        revalue_open_invoices(self.company, self.usd, DAY_2, user=self.user)
        sales_return = self._return("400", "SR-FX-5")
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("36000.00"))

        reverse_sales_return(sales_return, created_by=self.user)

        # العكس يعيد بالضبط ما خرج: 1100 يرجع 60,000 و4720 يرجع 10,000.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("60000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-10000.00"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-50000.00"))

    def test_remaining_for_allocation_stays_original_and_carrying_adds_fx(self):
        # المتبقي للتخصيص بالأساس الأصلي (30,000 بعد المرتجع) لأن
        # settled_invoice_fx هو الذي يضيف فرق إعادة التقييم ويحسب المحقق.
        # لو أضفناه هنا أيضًا لَحُسب الفرق مرتين ولاختل فرق التحصيل.
        revalue_open_invoices(self.company, self.usd, DAY_2, user=self.user)
        self.assertEqual(invoice_remaining_for_allocation(self.company, self.invoice), Decimal("50000.00"))

        self._return("400", "SR-FX-6")

        self.assertEqual(invoice_remaining_for_allocation(self.company, self.invoice), Decimal("30000.00"))
        remaining_fc, carrying = sales_invoice_carrying(self.company, self.invoice, DAY_3)
        self.assertEqual(remaining_fc, Decimal("600.00"))
        self.assertEqual(carrying, Decimal("36000.00"))

    def test_flexible_adjustment_tax_keeps_its_foreign_currency_total(self):
        from retail.services import compute_return_totals

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX-ADJ",
            invoice_date=DAY_1,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="نقل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("100"),
            account=self.company.accounts.filter(kind="revenue").first(),
        )
        SalesInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name="نقل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            amount=Decimal("100"),
            account=item.account,
            tax_rate=Decimal("14"),
        )
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="SR-FX-7",
            return_date=DAY_3,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        compute_return_totals(sales_return)

        # 100 دولار إضافة كاملة + ضريبتها 14 دولار: الحقلان بعملة الفاتورة،
        # والإجماليات الأساسية محوّلة بسعر 50.
        self.assertEqual(sales_return.adjustments_tax_total_fc, Decimal("14.00"))
        self.assertEqual(sales_return.tax_total_fc, Decimal("14.00"))
        self.assertEqual(sales_return.tax_total, Decimal("700.00"))
        self.assertEqual(sales_return.total_fc, Decimal("1114.00"))
        self.assertEqual(sales_return.total, Decimal("55700.00"))
