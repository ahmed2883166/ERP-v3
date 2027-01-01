"""مراجعة 2026-12-17 — بند ٧: مطابقة وردية نقطة البيع.

١) فاتورة **مختلطة** (نقدي + بنك) أُنشئت قبل الوردية ورُحّلت داخلها:
   دفعاتها لا يُعاد كتابتها عند الترحيل (بخلاف النقد/البنك)، فقياس القبض
   بوقت إنشاء الدفعة كان يُسقط نقديتها من المتوقع — فرق وهمي +النقدية.
٢) صرف من الدرج عُكس داخل الوردية: العكس يردّ النقد، واحتساب الصرف
   الأصلي في «المدفوع» كان يُنقص المتوقع بمبلغ لم يخرج — فرق وهمي +المبلغ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, SalesPayment
from retail.services import close_pos_session, post_sales_invoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from django.contrib.auth import get_user_model

User = get_user_model()


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PosCloseReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
            branch=cls.branch,
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_or_create_account(cls.company, "1020"),
            current_balance=Decimal("0"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="POS-REC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="pos-rec",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.cash.refresh_from_db()
        self.product.refresh_from_db()

    def _session(self, opening="1000"):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal(opening),
        )

    def test_mixed_invoice_drafted_before_shift_counts_cash_when_posted_inside(self):
        session = self._session()
        # فاتورة مختلطة كُتبت قبل الوردية: دفعاتها (٤٠٠ نقدي + ٦٠٠ بنك) أُنشئت
        # في المسودة، ثم رُحّلت الفاتورة داخل الوردية.
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-MIX-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.MIXED,
            status=SalesInvoice.Status.DRAFT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        cash_payment = SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("400"),
            payment_date=self.today,
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.bank,
            method=SalesPayment.Method.BANK,
            amount=Decimal("600"),
            payment_date=self.today,
        )
        # الدفعات كُتبت قبل فتح الوردية بساعة.
        backdated = session.opened_at - datetime.timedelta(hours=1)
        SalesPayment.objects.filter(invoice=invoice).update(created_at=backdated)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        # الدفعة لم يُعَد كتابتها: وقتها ما زال قبل الوردية.
        cash_payment.refresh_from_db()
        self.assertLess(cash_payment.created_at, session.opened_at)

        close_pos_session(session, counted_cash=Decimal("1400"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.expected_cash, Decimal("1400.00"))
        self.assertEqual(session.cash_difference, Decimal("0.00"))

    def test_reversed_drawer_payment_is_not_subtracted(self):
        session = self._session()
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("400"),
            transaction_date=self.today,
            description="صرف أُلغي",
            counterpart_account=get_or_create_account(self.company, "5200"),
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        reverse_treasury_transaction(txn, created_by=self.user)
        # الدرج كما كان: ١٠٠٠ (الصرف رُدّ بالعكس).
        close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(session.expected_cash, Decimal("1000.00"))
        self.assertEqual(session.cash_difference, Decimal("0.00"))
