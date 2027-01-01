"""تقارير «بتاريخ» كانت تقرأ الحالة الحالية — عكس يناير يمحو ديسمبر.

عائلتان هنا، وكلتاهما بنفس الخطأ: التقرير المؤرخ في الماضي يقرأ حالة
المستند اليوم بدل حركته حتى ذلك التاريخ.

1. ربحية الفواتير (`sales_by_invoice`): فلترة POSTED كانت تُسقط فاتورة
   ديسمبر المعكوسة في يناير من تقرير ديسمبر مع تكلفتها — صفر إيراد وصفر
   تكلفة، وهما في دفتر ٣١ ديسمبر.
2. أعمار العهد والنثريات (`custody_petty_cash_aging`): تسوية أو مصروف
   نثريات معكوس في يناير كان يسقط من رصيد ٣١ ديسمبر، فيختلف الدفتر
   الفرعي عن حساب 1020 في ذلك التاريخ.

الرقم في كل اختبار: التقرير قبل العكس يوري الرقم الأصلي ويطابق الدفتر
في تاريخه، وبعد العكس يوري المعكوس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account, post_journal, reverse_journal, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from modules.services import activate_core_modules
from partners.models import Customer
from petty_cash.services import add_expense, create_fund, reverse_expense, reverse_settlement, settle_fund
from reports.services import custody_petty_cash_aging, sales_by_invoice
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

DEC_1 = datetime.date(2026, 12, 1)
DEC_31 = datetime.date(2026, 12, 31)
JAN_31 = datetime.date(2027, 1, 31)


class _CompanyBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="asof-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )

    def _ledger(self, code, as_of_date):
        """رصيد الحساب من القيود الفعّالة حتى التاريخ (مدين − دائن)."""
        lines = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__lte=as_of_date,
            account__code=code,
        )
        return sum((line.debit - line.credit for line in lines), Decimal("0"))


class SalesByInvoiceReversalTests(_CompanyBase):
    """ربحية الفواتير بتاريخ: فاتورة ديسمبر معكوسة في يناير تبقى في ديسمبر."""

    def setUp(self):
        super().setUp()
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="ASOF-1",
            purchase_price=Decimal("60"),
            sale_price=Decimal("100"),
        )
        self.december = datetime.date(2026, 12, 5)
        self.january = datetime.date(2027, 1, 7)
        self.invoice = self._posted_invoice("ASOF-INV-1", self.december)

    def _posted_invoice(self, number, day):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=day,
            status=SalesInvoice.Status.POSTED,
            currency=self.company.currency,
            exchange_rate=Decimal("1"),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
            cogs_amount=Decimal("600"),
        )
        invoice.subtotal = Decimal("1000")
        invoice.tax_total = Decimal("140")
        invoice.total = Decimal("1140")
        invoice.save(update_fields=["subtotal", "tax_total", "total"])
        # قيد الفاتورة كما يرحّله المسار الحقيقي: 1100 مدين ١٬١٤٠ /
        # 4000 دائن ١٬٠٠٠ + 2100 دائن ١٤٠، مع تكلفة 6000/1200 بـ٦٠٠.
        entry = post_journal(
            company=self.company,
            entry_date=day,
            description=f"فاتورة بيع {number}",
            lines=[
                {"account": "1100", "debit": Decimal("1140"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
                {"account": "2100", "debit": Decimal("0"), "credit": Decimal("140")},
                {"account": "5000", "debit": Decimal("600"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal("600")},
            ],
            source_type="sales_invoice",
            source_id=str(invoice.pk),
            branch=self.branch,
            created_by=self.user,
        )
        invoice.journal_entry = entry
        invoice.save(update_fields=["journal_entry"])
        return invoice

    def _reverse_in(self, day):
        # العكس يقع فعلًا في ذلك اليوم: الساعة مثبَّتة عليه، فلا تاريخ مستقبلي.
        with override_settings(TEST_TODAY=day):
            reversal = reverse_journal(self.invoice.journal_entry, entry_date=day, created_by=self.user)
        self.invoice.status = SalesInvoice.Status.REVERSED
        self.invoice.save(update_fields=["status"])
        return reversal

    def test_december_report_keeps_the_invoice_and_matches_the_ledger_before_the_reversal(self):
        self._reverse_in(self.january)

        report = sales_by_invoice(self.company, DEC_1, DEC_31)

        self.assertEqual(len(report["rows"]), 1, "فاتورة ديسمبر تبقى في تقرير ديسمبر رغم عكسها في يناير")
        row = report["rows"][0]
        self.assertEqual(row["number"], "ASOF-INV-1")
        self.assertEqual(row["net_sales"], "1000.00")
        self.assertEqual(row["cogs"], "600.00")
        self.assertEqual(row["gross_profit"], "400.00")
        self.assertEqual(report["total_net_sales"], "1000.00")
        self.assertEqual(report["total_cogs"], "600.00")
        # ودفتر ٣١ ديسمبر يقول نفس الرقم: 4000 دائن ١٬٠٠٠ و5000 مدين ٦٠٠.
        self.assertEqual(self._ledger("4000", DEC_31), Decimal("-1000.00"))
        self.assertEqual(self._ledger("5000", DEC_31), Decimal("600.00"))

    def test_january_report_shows_the_reversal_as_its_own_negative_row(self):
        self._reverse_in(self.january)

        report = sales_by_invoice(self.company, datetime.date(2027, 1, 1), JAN_31)

        self.assertEqual(len(report["rows"]), 1, "أثر العكس يقع في يناير بسطر سالب")
        row = report["rows"][0]
        self.assertEqual(row["net_sales"], "-1000.00")
        self.assertEqual(row["cogs"], "-600.00")
        self.assertEqual(row["gross_profit"], "-400.00")
        self.assertEqual(row["invoice_date"], str(self.january))
        self.assertTrue(row["reversal"])
        self.assertEqual(report["total_net_sales"], "-1000.00")
        self.assertEqual(self._ledger("4000", JAN_31), Decimal("0.00"))

    def test_months_add_up_to_the_ledger(self):
        self._reverse_in(self.january)

        december = sales_by_invoice(self.company, DEC_1, DEC_31)
        january = sales_by_invoice(self.company, datetime.date(2027, 1, 1), JAN_31)
        both = sales_by_invoice(self.company, DEC_1, JAN_31)

        self.assertEqual(Decimal(december["total_net_sales"]) + Decimal(january["total_net_sales"]), Decimal("0.00"))
        self.assertEqual(both["total_net_sales"], "0.00", "ديسمبر ١٬٠٠٠ + يناير −١٬٠٠٠")
        self.assertEqual(both["total_cogs"], "0.00")
        self.assertEqual(len(both["rows"]), 2)
        self.assertEqual(self._ledger("4000", JAN_31), Decimal("0.00"))

    def test_invoice_reversed_inside_the_period_nets_to_zero_in_that_period(self):
        self._reverse_in(datetime.date(2026, 12, 20))

        report = sales_by_invoice(self.company, DEC_1, DEC_31)

        self.assertEqual(len(report["rows"]), 2, "الفاتورة وسطر عكسها في ديسمبر نفسه")
        self.assertEqual(report["total_net_sales"], "0.00")
        self.assertEqual(report["total_cogs"], "0.00")
        self.assertEqual(self._ledger("4000", DEC_31), Decimal("0.00"))


class PettyCashAgingReversalTests(_CompanyBase):
    """أعمار النثريات بتاريخ: عكس يناير لا يغيّر رصيد ٣١ ديسمبر."""

    def setUp(self):
        super().setUp()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الخزينة",
            branch=self.branch,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="ASOF-EMP",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company.currency,
        )
        self.fund = create_fund(
            company=self.company,
            name="صندوق النثريات",
            code="ASOF-PC",
            custodian=self.employee,
            approved_amount=Decimal("10000"),
            initial_funding_amount=Decimal("2000"),
            funding_treasury_account=self.cash,
            funding_date=datetime.date(2026, 1, 1),
            created_by=self.user,
            branch=self.branch,
        )

    def _petty_row(self, data):
        return next(row for row in data["rows"] if row["side"] == "petty_cash")

    def test_settlement_reversed_in_january_stays_in_the_december_balance(self):
        settlement = settle_fund(
            self.fund,
            replenishment_amount=Decimal("1000"),
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 12, 20),
            created_by=self.user,
        )
        with override_settings(TEST_TODAY=datetime.date(2027, 1, 10)):
            reverse_settlement(settlement.pk, actor=self.user)

        december = custody_petty_cash_aging(self.company, DEC_31)

        row = self._petty_row(december)
        self.assertEqual(row["total"], "3000.00", "٢٠٠٠ تمويل + ١٠٠٠ تسوية ٢٠ ديسمبر")
        # ودفتر 1020 في ٣١ ديسمبر: نفس الـ٣٬٠٠٠ (لا فرق غير مُوزَّع).
        self.assertEqual(self._ledger("1020", DEC_31), Decimal("3000.00"))
        self.assertEqual(december["unallocated_total"], "0.00")

        january = custody_petty_cash_aging(self.company, JAN_31)
        self.assertEqual(self._petty_row(january)["total"], "2000.00", "بعد العكس في يناير رجع ٢٠٠٠")
        self.assertEqual(self._ledger("1020", JAN_31), Decimal("2000.00"))

    def test_expense_reversed_in_january_stays_in_the_december_balance(self):
        expense = add_expense(
            self.fund,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("500"),
            description="قرطاسية",
            receipt_ref="ASOF-RCPT-1",
            expense_date=datetime.date(2026, 12, 22),
            created_by=self.user,
        )
        with override_settings(TEST_TODAY=datetime.date(2027, 1, 9)):
            reverse_expense(expense.pk, actor=self.user, entry_date=datetime.date(2027, 1, 9))

        december = custody_petty_cash_aging(self.company, DEC_31)

        row = self._petty_row(december)
        self.assertEqual(row["total"], "1500.00", "٢٠٠٠ تمويل − ٥٠٠ مصروف ٢٢ ديسمبر")
        self.assertEqual(self._ledger("1020", DEC_31), Decimal("1500.00"))
        self.assertEqual(december["unallocated_total"], "0.00")
        # وشاشة الصندوق نفسها (نفس تعريف الرصيد) تقول ١٥٠٠ في ٣١ ديسمبر.
        self.assertEqual(self.fund.balance_as_of(DEC_31), Decimal("1500.00"))

        january = custody_petty_cash_aging(self.company, JAN_31)
        self.assertEqual(self._petty_row(january)["total"], "2000.00", "بعد عكس المصروف في يناير رجع ٢٠٠٠")
        self.assertEqual(self.fund.balance_as_of(JAN_31), Decimal("2000.00"))
