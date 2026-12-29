"""هـ٢ — عمولة مندوب المبيعات: استحقاق عند الترحيل، وربط حسابات صريح.

القواعد المحاسبية المقصودة (الصح زي الشركات):
* العمولة تُحسب على صافي إيراد الفاتورة المرحّل فعلًا (بعد الخصم والإضافات)،
  لا على الإجمالي قبل الضريبة، ولا تدخل في ذمة العميل.
* تُستحق بقيد مستقل الطرفين: مدين مصروف عمولة المندوبين / دائن عمولة
  مستحقة للمندوبين — ثم تُسوّى بسداد من الخزينة.
* الحسابان من ربط إعدادات الشركة؛ غياب الربط يرفض الترحيل برسالة تسمّي
  الناقص، ولا يُنشأ حساب في الشجرة تلقائيًا.
* سيناريو التكرار: ترحيل ثانٍ لا يضاعف الاستحقاق، وعكس الفاتورة يعكس العمولة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import effective_journal_lines, get_account
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesmanCommissionSettlement,
    SalesmanCommissionSettings,
)
from retail.services import (
    post_commission_settlement,
    post_sales_invoice,
    reverse_sales_invoice,
    salesman_commission_outstanding,
)
from treasury.models import TreasuryAccount


def _account(company, code, name, kind):
    return ChartOfAccount.objects.get_or_create(company=company, code=code, defaults={"name_ar": name, "kind": kind})[0]


def _link(company):
    settings_row = SalesmanCommissionSettings.objects.create(
        company=company,
        expense_account=_account(company, "6310", "مصروف عمولة المندوبين", ChartOfAccount.Kind.EXPENSE),
        payable_account=_account(company, "2230", "عمولة مندوبين مستحقة", ChartOfAccount.Kind.LIABILITY),
    )
    return settings_row


def _invoice(company, branch, customer, *, rate, salesman, price="1000"):
    invoice = SalesInvoice.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        invoice_date=datetime.date.today(),
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        status=SalesInvoice.Status.APPROVED,
        salesman=salesman,
        commission_rate=Decimal(rate),
    )
    product = Product.objects.create(
        company=company,
        name="خدمة عمولة",
        sku=f"SVC-COMM-{rate}",
        purchase_price=Decimal("0"),
        sale_price=Decimal(price),
        cost_method="FIFO",
        is_service=True,
    )
    SalesInvoiceLine.objects.create(
        invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal(price), tax_rate=Decimal("0")
    )
    return invoice


def _gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class SalesmanCommissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل عمولة", opening_balance=0)

    def test_commission_accrued_on_posting(self):
        _link(self.company)
        invoice = _invoice(self.company, self.branch, self.customer, rate="5", salesman=self.user)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.commission_amount, Decimal("50.00"))
        self.assertEqual(_gl(self.company, "6310"), Decimal("50.00"))
        self.assertEqual(_gl(self.company, "2230"), Decimal("-50.00"))
        # ذمة العميل لا تتأثر بالعمولة: الإجمالي كامل على 1100.
        self.assertEqual(_gl(self.company, "1100"), Decimal("1000.00"))

    def test_no_commission_without_salesman(self):
        # بلا مندوب: لا عمولة ولا حاجة لربط حسابات — الترحيل يمشي عادي.
        invoice = _invoice(self.company, self.branch, self.customer, rate="0", salesman=None)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.commission_amount, Decimal("0.00"))

    def test_missing_mapping_refuses_posting(self):
        invoice = _invoice(self.company, self.branch, self.customer, rate="5", salesman=self.user)
        with self.assertRaisesMessage(ValueError, "ربط حسابات عمولة المندوبين ناقص"):
            post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)
        self.assertIsNone(invoice.journal_entry_id)
        self.assertEqual(_gl(self.company, "6310"), Decimal("0"))

    def test_repeat_posting_does_not_double_accrue(self):
        _link(self.company)
        invoice = _invoice(self.company, self.branch, self.customer, rate="5", salesman=self.user)
        post_sales_invoice(invoice, created_by=self.user)
        with self.assertRaises(ValueError):
            post_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(_gl(self.company, "6310"), Decimal("50.00"))
        self.assertEqual(_gl(self.company, "2230"), Decimal("-50.00"))

    def test_reversal_reverses_commission(self):
        _link(self.company)
        invoice = _invoice(self.company, self.branch, self.customer, rate="5", salesman=self.user)
        post_sales_invoice(invoice, created_by=self.user)
        reverse_sales_invoice(invoice, created_by=self.user, reason="اختبار عكس العمولة")
        self.assertEqual(_gl(self.company, "6310"), Decimal("0.00"))
        self.assertEqual(_gl(self.company, "2230"), Decimal("0.00"))


class SalesmanCommissionSettlementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل سداد", opening_balance=0)
        _link(self.company)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000"),
        )
        invoice = _invoice(self.company, self.branch, self.customer, rate="5", salesman=self.user)
        post_sales_invoice(invoice, created_by=self.user)
        self.invoice = invoice

    def _settlement(self, amount):
        return SalesmanCommissionSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            salesman=self.user,
            settlement_date=datetime.date.today(),
            treasury_account=self.cash,
            amount=Decimal(amount),
        )

    def test_outstanding_tracks_accrual(self):
        self.assertEqual(salesman_commission_outstanding(self.company, self.user), Decimal("50.00"))

    def test_settlement_clears_payable(self):
        settlement = self._settlement("50")
        post_commission_settlement(settlement, created_by=self.user, confirm_negative_treasury=True)
        settlement.refresh_from_db()
        self.assertTrue(settlement.number)
        self.assertEqual(_gl(self.company, "2230"), Decimal("0.00"))
        self.assertEqual(salesman_commission_outstanding(self.company, self.user), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("950.00"))

    def test_settlement_cannot_exceed_outstanding(self):
        settlement = self._settlement("60")
        with self.assertRaisesMessage(ValueError, "أكبر من العمولة المستحقة"):
            post_commission_settlement(settlement, created_by=self.user, confirm_negative_treasury=True)
        settlement.refresh_from_db()
        self.assertIsNone(settlement.journal_entry_id)
        self.assertEqual(_gl(self.company, "2230"), Decimal("-50.00"))

    def test_settlement_posts_once(self):
        settlement = self._settlement("50")
        post_commission_settlement(settlement, created_by=self.user, confirm_negative_treasury=True)
        with self.assertRaisesMessage(ValueError, "مرحّل بالفعل"):
            post_commission_settlement(settlement, created_by=self.user, confirm_negative_treasury=True)
        self.assertEqual(_gl(self.company, "2230"), Decimal("0.00"))
