"""تسوية إقرار القيمة المضافة مع الدفتر عند عكس فاتورة (٢٠ ديسمبر ٢٠٢٦).

العكس يُخصم **مرة واحدة** من صافي المستندات في شهر العكس
(`reports.services._reversed_within_period`)، ولا يمسّ المستحق المُعلَن على
الإقرار السابق. فالهوية التي تربط الإقرار بالدفتر:

    رصيد 2100 آخر الفترة = المستحق على الإقرارات السابقة + صافي الإقرار

وتُعرض حدودها الثلاثة في `vat_preview` صراحةً. هذه التستات تحرس الهوية من
الكسر وتوثّق أن المبالغ نفسها لم تتغير.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_account, get_or_create_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from tax.models import VatReturn
from tax.services import settle_vat_return, vat_preview
from treasury.models import TreasuryAccount

JAN_START = datetime.date(2026, 1, 1)
JAN_END = datetime.date(2026, 1, 31)
FEB_START = datetime.date(2026, 2, 1)
FEB_END = datetime.date(2026, 2, 28)
MAR_START = datetime.date(2026, 3, 1)
MAR_END = datetime.date(2026, 3, 31)


class VatReversalReconciliationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: بيانات ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    # ————— بناء الحالة —————
    def _accrue(self, amount, day):
        """ضريبة مخرجات مستحقة: دائن 2100."""
        post_journal(
            company=self.company,
            entry_date=day,
            description="ضريبة مخرجات",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
        )

    def _input(self, amount, day):
        """عكس/ضريبة مدخلات: مدين 2100."""
        post_journal(
            company=self.company,
            entry_date=day,
            description="عكس ضريبة مخرجات",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
        )

    def _declared_return(self, period_start, period_end, net):
        """إقرار مُعلن (مُقدَّم) بصافي معلن — بلا سداد."""
        if net > 0:
            self._accrue(net, period_end - datetime.timedelta(days=5))
        elif net < 0:
            self._input(-net, period_end - datetime.timedelta(days=5))
        return self._return_row(period_start, period_end, net)

    def _return_row(self, period_start, period_end, net):
        """صف الإقرار المُعلن وحده، بلا حركة دفتر."""
        return VatReturn.objects.create(
            company=self.company,
            period_start=period_start,
            period_end=period_end,
            status=VatReturn.Status.SUBMITTED,
            output_tax=net if net > 0 else Decimal("0"),
            input_tax=Decimal("0") if net > 0 else -net,
            opening_balance=Decimal("0"),
            net_payable=net,
            created_by=self.user,
        )

    def _trial_balance(self, day):
        """رصيد 2100 (دائن − مدين) آخر اليوم من القيود الفعّالة."""
        from accounting.services import EFFECTIVE_STATUSES

        rows = (
            self._account_lines()
            .filter(entry__status__in=EFFECTIVE_STATUSES, entry__entry_date__lte=day)
            .aggregate(credit=Sum("credit"), debit=Sum("debit"))
        )
        return (rows["credit"] or Decimal("0")) - (rows["debit"] or Decimal("0"))

    def _account_lines(self):
        from accounting.models import JournalLine

        return JournalLine.objects.filter(
            entry__company=self.company, account=get_or_create_account(self.company, "2100")
        )

    def _assert_reconciles(self, period_start, period_end, expected_net):
        preview = vat_preview(self.company, period_start, period_end)
        ledger = self._trial_balance(period_end)
        context = (
            f"افتتاحي={preview['opening_balance']} مخرجات={preview['output_tax']} "
            f"مدخلات={preview['input_tax']} أخرى={preview['other_movements']} "
            f"سابق={preview['prior_declared_outstanding']} مدفوع={preview['paid_this_period']} صافي={preview['net_payable']} "
            f"إجمالي={preview['total_payable']} دفتر={ledger}"
        )
        self.assertEqual(Decimal(preview["net_payable"]), expected_net, context)
        self.assertEqual(Decimal(preview["period_net"]), Decimal(preview["net_payable"]), context)
        self.assertEqual(
            Decimal(preview["total_payable"]),
            Decimal(preview["prior_declared_outstanding"])
            + Decimal(preview["period_net"])
            - Decimal(preview["paid_this_period"]),
            context,
        )
        self.assertEqual(Decimal(preview["total_payable"]), ledger, f"سطر التسوية لا يطابق الدفتر: {context}")
        return preview

    # ————— ١. عكس داخل شهر الإقرار (الحالة الأصلية) —————
    def test_reversal_inside_month_reconciles(self):
        self._declared_return(JAN_START, JAN_END, Decimal("1400"))  # يناير مُعلن 1400
        self._input(Decimal("1400"), datetime.date(2026, 2, 5))  # عكس الفاتورة داخل فبراير
        self._accrue(Decimal("700"), datetime.date(2026, 2, 10))  # استحقاق فبراير

        preview = self._assert_reconciles(FEB_START, FEB_END, Decimal("-700.00"))

        # المستحق المُعلن يظهر في السطر بدل أن يختفي في فرق غير مفسَّر.
        self.assertEqual(Decimal(preview["prior_declared_outstanding"]), Decimal("1400.00"))
        self.assertEqual(Decimal(preview["total_payable"]), Decimal("700.00"))

    # ————— ٢. عكس وقع في شهر سابق: أثره يُرحّل افتتاحيًا ولا يتكرر —————
    def test_reversal_in_prior_month(self):
        # يناير: استحقاق 1400 ثم عكسه في الشهر نفسه، وإقرار يناير مُعلن 1400.
        self._accrue(Decimal("1400"), datetime.date(2026, 1, 20))
        self._input(Decimal("1400"), datetime.date(2026, 1, 25))  # قبل تقديم الإقرار
        self._return_row(JAN_START, JAN_END, Decimal("1400"))
        # فبراير: استحقاق جديد فقط — لا حركة عكس ثانية.
        self._accrue(Decimal("700"), datetime.date(2026, 2, 10))

        preview = self._assert_reconciles(FEB_START, FEB_END, Decimal("-700.00"))
        # العكس خفّض الافتتاحي مرة واحدة (0 − 1400)، ولم يُخصم من جديد.
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("-1400.00"))
        # استحقاق فبراير قيد يدوي (لا فاتورة) فيظهر في «حركات أخرى» مرة واحدة.
        self.assertEqual(Decimal(preview["other_movements"]), Decimal("700.00"))
        self.assertEqual(Decimal(preview["prior_declared_outstanding"]), Decimal("1400.00"))

    # ————— ٣. عكس + استحقاق جديد + ضريبة مدخلات في الشهر نفسه —————
    def test_reversal_plus_new_accrual_and_input_same_month(self):
        self._declared_return(JAN_START, JAN_END, Decimal("1400"))
        self._input(Decimal("1400"), datetime.date(2026, 2, 5))  # عكس
        self._accrue(Decimal("700"), datetime.date(2026, 2, 10))  # استحقاق جديد
        self._input(Decimal("200"), datetime.date(2026, 2, 15))  # مدخلات الشهر

        preview = self._assert_reconciles(FEB_START, FEB_END, Decimal("-900.00"))
        self.assertEqual(Decimal(preview["prior_declared_outstanding"]), Decimal("1400.00"))

    # ————— ٤. الشهر اللي بعده ما اتأثرش بالعكس —————
    def test_following_month_carries_the_reconciled_balance(self):
        self._declared_return(JAN_START, JAN_END, Decimal("1400"))
        self._input(Decimal("1400"), datetime.date(2026, 2, 5))
        self._accrue(Decimal("700"), datetime.date(2026, 2, 10))
        self._assert_reconciles(FEB_START, FEB_END, Decimal("-700.00"))

        self._accrue(Decimal("300"), datetime.date(2026, 3, 10))  # مارس
        preview = self._assert_reconciles(MAR_START, MAR_END, Decimal("-400.00"))
        # لا يتكرر أثر العكس في مارس: الرصيد الدائن يُرحّل افتتاحيًا مرة واحدة.
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("-700.00"))
        self.assertEqual(Decimal(preview["total_payable"]), Decimal("1000.00"))

    # ————— ٥. إقرار الفترة الجارية مسدَّد داخل فترته —————
    def test_current_return_paid_inside_its_period(self):
        self._accrue(Decimal("1400"), datetime.date(2026, 1, 20))
        jan = self._return_row(JAN_START, JAN_END, Decimal("1400"))
        settle_vat_return(
            jan,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 1, 28),
            amount=Decimal("1400"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        preview = self._assert_reconciles(JAN_START, JAN_END, Decimal("1400.00"))
        self.assertEqual(Decimal(preview["paid_this_period"]), Decimal("1400.00"))
        self.assertEqual(Decimal(preview["total_payable"]), Decimal("0.00"))

    # ————— ٦. إقرار دائن استُرد نقدًا داخل فترته —————
    def test_credit_return_refunded_inside_its_period(self):
        """الاسترداد يُسجَّل صف دفعة سالبًا، والسطر يقفل على صفر."""
        self._input(Decimal("700"), datetime.date(2026, 1, 20))
        jan = self._return_row(JAN_START, JAN_END, Decimal("-700"))
        settle_vat_return(
            jan,
            treasury_account=self.cash,
            settlement_date=datetime.date(2026, 1, 28),
            amount=Decimal("700"),
            user=self.user,
            confirm_negative_treasury=True,
            allow_credit_refund=True,
        )
        preview = self._assert_reconciles(JAN_START, JAN_END, Decimal("-700.00"))
        self.assertEqual(Decimal(preview["paid_this_period"]), Decimal("-700.00"))
        self.assertEqual(Decimal(preview["total_payable"]), Decimal("0.00"))
        # صف الدفعة السالب بقى موجود (فك قيد ck_vat_payment_amount_positive):
        # كان مؤجَّلًا هنا بتعليق، والاسترداد دلوقتي موثَّق في السجل كما
        # يُوثَّق السداد — مربوطًا بحركة الخزينة وقيد التسوية.
        # ولا حساب مزدوج: «المسدَّد» (vat_return_paid_amount) يستثني
        # الصفوف السالبة، و`paid_this_period` يُقرأ من حركات الخزينة لا من
        # الصفوف — فالسطر يقفل على صفر كما كان (المبالغ فوق لم تتغير).
        jan.refresh_from_db()
        refund_rows = jan.payments.filter(amount__lt=0)
        self.assertEqual(refund_rows.count(), 1)
        self.assertEqual(refund_rows.first().amount, Decimal("-700.00"))
        self.assertIsNotNone(refund_rows.first().treasury_transaction_id)
        self.assertEqual(Decimal(str(jan.paid_amount)), Decimal("0.00"))
