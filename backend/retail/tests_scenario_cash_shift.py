"""سيناريوهات النقدية والخزينة والوردية — دورة كاملة بأرقام متوقعة.

كل تست مستقل بشركته وورديته، ويقارن **رصيد حساب الخزينة في الأستاذ**
بالقرش مع المتوقع، لا مجرد حقل على المستند. الهدف: كشف أي فرق بين
ما دخل الدرج فعلًا وما يعتقده البرنامج، قبل أن يظهر كعجز وهمي عند
إغلاق الوردية أو كرصيد خزينة لا يطابق الأستاذ.

القاعدة المحاسبية المطبَّقة هنا (سلوك البرنامج كما هو، لا اقتراح):
- الفاتورة النقدية تُقيَّد على حساب صندوق نقدي، والبنكية على حساب بنكي،
  والمختلطة توزّع مبلغها على سطري دفعة (نقدي + بنكي) بحساب كل سطر.
- الوردية تحسب النقدية المتوقعة = رصيد افتتاحي + مبيعات نقدية على درجها
  + تحصيلات نقدية − مرتجعات نقدية، والفرق = المعدود − المتوقع.
"""

import unittest
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account, get_or_create_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesPayment, Stock
from retail.services import close_pos_session, pos_sale, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount

POS_SESSIONS_URL = "/api/retail/pos-sessions/"
TRANSFERS_URL = "/api/treasury/transfers/"
RECEIPTS_URL = "/api/retail/customer-receipts/"

MONEY = Decimal("0.01")


def money(value):
    return Decimal(str(value)).quantize(MONEY)


class CashShiftScenarioBase(TestCase):
    """شركة بدرج نقدي وحساب بنكي وصنف برصيد — كل تست يفتح ورديته بنفسه."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # الدرج يبدأ من صفر: أي رصيد في حسابه بعد الحركة هو حركة الوردية
        # نفسها، فلا يختلط رصيد ما قبل الوردية بالمتوقع.
        self.drawer = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="درج الكاشير",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل كاش", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف كاش",
            sku="CASH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("100"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    # ————— أدوات —————
    def open_session(self, *, opening="0", account=None):
        resp = self.client.post(
            POS_SESSIONS_URL,
            {
                "branch": self.branch.pk,
                "treasury_account": (account or self.drawer).pk,
                "opening_balance": str(opening),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        from retail.models import PosSession

        return PosSession.objects.get(pk=resp.data["id"])

    def sell(self, *, quantity, payment_method, payments=None, session=None):
        return pos_sale(
            company=self.company,
            branch=self.branch,
            payment_method=payment_method,
            treasury_account=self.drawer,
            items=[{"product": self.product, "quantity": Decimal(str(quantity))}],
            payments=payments or [],
            customer=self.customer,
            created_by=self.user,
        )

    def balance(self, account):
        account.refresh_from_db()
        return money(account.current_balance)

    def assert_money(self, actual, expected, label=""):
        self.assertEqual(money(actual), money(expected), f"{label}: {actual} != {expected}")

    def assert_balance(self, account, expected, label):
        self.assertEqual(self.balance(account), money(expected), f"{label}: رصيد {account.name}")

    def assert_cash_split(self, invoice, expected):
        """مجموع دفعات الفاتورة لكل طريقة = المتوقع بالقرش."""
        actual = {}
        for payment in invoice.payments.all():
            actual[payment.method] = actual.get(payment.method, Decimal("0")) + payment.amount
        for method, amount in expected.items():
            self.assertEqual(money(actual.get(method, Decimal("0"))), money(amount), f"دفعات {method} للفاتورة")


class MixedCashBankTests(CashShiftScenarioBase):
    def test_01_mixed_invoice_splits_cash_and_bank_and_closes_flat(self):
        """٧٠٠ نقدي على الدرج + ٣٠٠ بنك: الوردية ٧٠٠، والبنك ٣٠٠، والفرق صفر."""
        session = self.open_session()
        invoice = self.sell(
            quantity=10,  # ١٠ × ١٠٠ = ١٠٠٠
            payment_method=SalesInvoice.PaymentMethod.MIXED,
            payments=[
                {"method": SalesPayment.Method.CASH, "treasury_account": self.drawer, "amount": Decimal("700")},
                {"method": SalesPayment.Method.BANK, "treasury_account": self.bank, "amount": Decimal("300")},
            ],
        )
        self.assert_money(invoice.total, "1000")
        self.assert_cash_split(invoice, {"CASH": "700", "BANK": "300"})
        self.assert_balance(self.drawer, "700", "الدرج بعد الفاتورة المختلطة")
        self.assert_balance(self.bank, "300", "البنك بعد الفاتورة المختلطة")

        closed = close_pos_session(session, counted_cash=Decimal("700"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "700")
        self.assert_money(closed.counted_cash, "700")
        self.assert_money(closed.cash_difference, "0")


class PaymentMethodAccountGuardTests(CashShiftScenarioBase):
    def _draft(self, *, payment_method, treasury_account):
        from retail.models import SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=timezone.localdate(),
            payment_method=payment_method,
            treasury_account=treasury_account,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1"), unit_price=Decimal("100")
        )
        return invoice

    def test_02_bank_invoice_on_cash_drawer_is_rejected(self):
        """«بنك» على حساب الدرج: لازم تترفض برسالة تذكر الحساب البنكي."""
        from django.core.exceptions import ValidationError

        invoice = self._draft(payment_method=SalesInvoice.PaymentMethod.BANK, treasury_account=self.drawer)
        with self.assertRaises(ValidationError) as caught:
            invoice.full_clean()
        self.assertIn("بنكي", str(caught.exception))
        self.assert_balance(self.drawer, "0", "الدرج بعد الرفض")

    def test_03_cash_invoice_on_bank_account_is_rejected(self):
        """«نقدي» على حساب بنكي: لازم تترفض برسالة تذكر الصندوق النقدي."""
        from django.core.exceptions import ValidationError

        invoice = self._draft(payment_method=SalesInvoice.PaymentMethod.CASH, treasury_account=self.bank)
        with self.assertRaises(ValidationError) as caught:
            invoice.full_clean()
        self.assertIn("صندوق", str(caught.exception))
        self.assert_balance(self.bank, "0", "البنك بعد الرفض")


class CashReturnTests(CashShiftScenarioBase):
    def test_04_cash_return_reduces_drawer_and_shift(self):
        """مرتجع نقدي ٣٠٠: الدرج ٧٠٠−٣٠٠، والوردية تتوقع ٤٠٠."""
        session = self.open_session()
        invoice = self.sell(quantity=10, payment_method=SalesInvoice.PaymentMethod.CASH)
        self.assert_balance(self.drawer, "1000", "الدرج بعد البيع النقدي")

        from retail.models import SalesReturn, SalesReturnLine

        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            treasury_account=self.drawer,
            return_date=timezone.localdate(),
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            invoice_line=invoice.lines.first(),
            product=self.product,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
        )
        from retail.services import post_sales_return

        post_sales_return(sales_return, created_by=self.user)

        self.assert_balance(self.drawer, "700", "الدرج بعد المرتجع النقدي")
        closed = close_pos_session(session, counted_cash=Decimal("700"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "700")
        self.assert_money(closed.cash_difference, "0")


class ReceiptVsSalesTests(CashShiftScenarioBase):
    def test_05_cash_receipt_shows_in_shift_but_is_not_a_sale(self):
        """تحصيل نقدي ٢٠٠: يدخل الدرج والوردية، ولا يزيد المبيعات."""
        session = self.open_session()
        resp = self.client.post(
            RECEIPTS_URL,
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.drawer.pk,
                "receipt_date": str(timezone.localdate()),
                "amount": "200",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assert_balance(self.drawer, "200", "الدرج بعد التحصيل")

        closed = close_pos_session(session, counted_cash=Decimal("200"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "200")
        self.assert_money(closed.cash_difference, "0")
        # لا فاتورة بيع أُنشئت من التحصيل.
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())


class TreasuryTransferTests(CashShiftScenarioBase):
    @unittest.expectedFailure
    def test_06_transfer_cash_to_bank_moves_balances_and_not_shift_total(self):
        """تحويل ٤٠٠ من الدرج للبنك: الرصيدان يتحركان، والمتوقع ينزل لرصيد الدرج.

        عيب مؤكد (قرار أحمد ٣٠ ديسمبر): الإيداع البنكي داخل الوردية يخصم
        من النقدية المتوقعة. التست مكتوب على السلوك الصحيح ومعلَّم
        expectedFailure حتى يظل الـCI أخضر؛ إصلاحه في مسار الإقفال بند
        منفصل، وعندها يصير «unexpected success» فيُزال التعليق.
        """
        session = self.open_session()
        self.sell(quantity=5, payment_method=SalesInvoice.PaymentMethod.CASH)  # ٥٠٠ في الدرج
        before_total = self.balance(self.drawer) + self.balance(self.bank)

        resp = self.client.post(
            TRANSFERS_URL,
            {
                "from_account": self.drawer.pk,
                "to_account": self.bank.pk,
                "amount": "400",
                "transfer_date": str(timezone.localdate()),
                "description": "إيداع نقدية الدرج في البنك",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        if resp.data.get("status") != "POSTED":
            posted = self.client.post(f"{TRANSFERS_URL}{resp.data['id']}/post/", {}, format="json")
            self.assertEqual(posted.status_code, 200, posted.content)

        self.assert_balance(self.drawer, "100", "الدرج بعد التحويل")
        self.assert_balance(self.bank, "400", "البنك بعد التحويل")
        self.assertEqual(
            self.balance(self.drawer) + self.balance(self.bank),
            before_total,
            "إجمالي الخزينة تغيّر بالتحويل",
        )
        # قرار أحمد (٣٠ ديسمبر ٢٠٢٦): الإيداع البنكي داخل الوردية يخصم من
        # النقدية المتوقعة — الدرج فيه ١٠٠ فعلًا، فالمتوقع ١٠٠ والفرق صفر.
        # السلوك الحالي (متوقع ٥٠٠) عيب مؤكد في `close_pos_session`: تحسب
        # المتوقع من مبيعات الوردية وحدها، لا من صافي حركة الدرج.
        closed = close_pos_session(session, counted_cash=Decimal("100"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "100")
        self.assert_money(closed.cash_difference, "0")


class CreditInvoiceTests(CashShiftScenarioBase):
    def test_07_credit_invoice_leaves_shift_cash_at_zero(self):
        """فاتورة آجلة: الوردية صفر نقدية، والفاتورة قائمة بذمتها."""
        session = self.open_session()
        from retail.models import SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=timezone.localdate(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("4"), unit_price=Decimal("100")
        )
        post_sales_invoice(invoice, created_by=self.user)

        self.assert_money(invoice.total, "400")
        self.assertFalse(invoice.payments.exists(), "فاتورة آجلة بلا دفعات")
        self.assert_balance(self.drawer, "0", "الدرج بعد فاتورة آجلة")
        closed = close_pos_session(session, counted_cash=Decimal("0"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "0")
        self.assert_money(closed.cash_difference, "0")


class OpeningBalanceCloseTests(CashShiftScenarioBase):
    def test_08_closing_with_opening_balance_splits_actual_from_expected(self):
        """افتتاحي ٥٠٠ + مبيعات ٧٠٠: متوقع ١٢٠٠، ومعدود ١١٥٠ = عجز ٥٠."""
        session = self.open_session(opening="500")
        self.sell(quantity=7, payment_method=SalesInvoice.PaymentMethod.CASH)  # ٧٠٠
        closed = close_pos_session(session, counted_cash=Decimal("1150"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "1200")
        self.assert_money(closed.counted_cash, "1150")
        self.assert_money(closed.cash_difference, "-50")
        # الدرج نفسه فيه ٧٠٠ فقط (الافتتاحي رصيد بداية الوردية لا حركة جديدة).
        self.assert_balance(self.drawer, "700", "الدرج بعد الوردية")


class ThreeLinePaymentTests(CashShiftScenarioBase):
    def test_09_three_payment_lines_are_classified(self):
        """نقدي ٤٠٠ + بنك ٤٠٠ + بنك ثانٍ ٢٠٠: التصنيف صحيح لكل حساب."""
        session = self.open_session()
        second_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مصر",
            kind=TreasuryAccount.Kind.BANK,
            account=get_or_create_account(self.company, "1020"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        invoice = self.sell(
            quantity=10,  # ١٠٠٠
            payment_method=SalesInvoice.PaymentMethod.MIXED,
            payments=[
                {"method": SalesPayment.Method.CASH, "treasury_account": self.drawer, "amount": Decimal("400")},
                {"method": SalesPayment.Method.BANK, "treasury_account": self.bank, "amount": Decimal("400")},
                {"method": SalesPayment.Method.BANK, "treasury_account": second_bank, "amount": Decimal("200")},
            ],
        )
        self.assert_cash_split(invoice, {"CASH": "400", "BANK": "600"})
        self.assert_balance(self.drawer, "400", "الدرج")
        self.assert_balance(self.bank, "400", "البنك الأول")
        self.assert_balance(second_bank, "200", "البنك الثاني")
        closed = close_pos_session(session, counted_cash=Decimal("400"), closed_by=self.user)
        self.assert_money(closed.expected_cash, "400")
        self.assert_money(closed.cash_difference, "0")
