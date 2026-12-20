"""سداد تأمينات الموظفين للجهة على حركة الدفع نفسها (٢٠/١٢/٢٠٢٦).

القرار: لا مستند سداد منفصل. السداد يخرج من مسار الدفع القائم (نقدية ·
بنك · شيك صادر)، والحماية على الحركة: الجهة والشهر عليها، والسقف من
المرتبات المرحّلة للشهر ومن رصيد ٢٢١٠، والفرق غير الموزّع مخزَّن وظاهر.

كل اختبار هنا يفشل على ما قبل التغيير: الحقول غير موجودة والحارس غير قائم.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, get_or_create_account, post_journal
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from core.services import create_fiscal_year
from hr.models import Employee, PayrollCycle, PayrollResult, PayrollResultLine
from hr.tests import make_company, make_user
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

PERIOD = "2026-03"
PERIOD_START = datetime.date(2026, 3, 1)
PERIOD_END = datetime.date(2026, 3, 31)
PAY_DATE = datetime.date(2026, 3, 31)
AUTHORITY = "الهيئة القومية للتأمين الاجتماعي"
EMPLOYEE_SHARE = Decimal("600")
EMPLOYER_SHARE = Decimal("400")
ACCRUED = EMPLOYEE_SHARE + EMPLOYER_SHARE


class InsurancePaymentBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        create_fiscal_year(self.company, 2026)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-INS-1",
            full_name_ar="موظف تأمينات",
            hire_date=datetime.date(2024, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )
        self._posted_payroll()
        self._post_payable_entry(ACCRUED)
        self.cash = self._treasury("الصندوق", TreasuryAccount.Kind.CASH, "1000")
        self.bank = self._treasury("البنك", TreasuryAccount.Kind.BANK, "1010")

    def _posted_payroll(self):
        """دورة مرتبات مرحّلة بسطور اشتراكات الشهر (لقطة لا تُعاد حسابها)."""
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            payment_date=PAY_DATE,
            status=PayrollCycle.Status.APPROVED,
        )
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=self.employee,
            branch=self.branch,
            basic_salary_snapshot=Decimal("10000"),
            earnings_total=Decimal("10000"),
            employee_deductions_total=EMPLOYEE_SHARE,
            employer_share_total=EMPLOYER_SHARE,
            net_pay=Decimal("9400"),
            company_cost=Decimal("10400"),
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="INS-EMP",
            name_snapshot="اشتراكات التأمينات — الموظف",
            kind_snapshot="deduction",
            amount=EMPLOYEE_SHARE,
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="INS-EMPR",
            name_snapshot="اشتراكات التأمينات — صاحب العمل",
            kind_snapshot="employer_share",
            amount=EMPLOYER_SHARE,
        )
        # الترحيل بعد بناء النتائج: النتيجة لا تُعدَّل بعد الترحيل (حارس النموذج).
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=PayrollCycle.Status.POSTED)

    def _post_payable_entry(self, amount):
        post_journal(
            company=self.company,
            entry_date=PERIOD_START,
            description="ترحيل اشتراكات تأمينات الشهر",
            lines=[
                {"account": get_or_create_account(self.company, "6200"), "debit": amount, "credit": Decimal("0")},
                {"account": get_or_create_account(self.company, "2210"), "debit": Decimal("0"), "credit": amount},
            ],
            source_type="test_payroll_insurance",
            source_id="1",
            created_by=self.admin,
            branch=self.branch,
        )

    def _treasury(self, name, kind, code):
        return TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=kind,
            account=get_account(self.company, code),
            current_balance=Decimal("100000"),
            branch=self.branch,
        )

    def pay(self, amount, *, account=None, authority=AUTHORITY, period=PERIOD, user=None, date=PAY_DATE, branch=None):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account or self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal(str(amount)),
            transaction_date=date,
            description=f"سداد تأمينات {period}",
            counterpart_account=get_or_create_account(self.company, "2210"),
            created_by=user or self.admin,
            branch=branch or self.branch,
            # الخزينة في التست بلا قيد افتتاحي: رصيدها الدفتري صفر، والحارس
            # السالب يطلب تأكيدًا صريحًا — وهو حارس منتج سليم لا نعطّله.
            confirm_negative_treasury=True,
            insurance_authority=authority,
            insurance_period=period,
        )

    def payable_balance(self):
        lines = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
            account=get_or_create_account(self.company, "2210"),
        )
        totals = {"credit": Decimal("0"), "debit": Decimal("0")}
        for line in lines:
            totals["credit"] += line.credit
            totals["debit"] += line.debit
        return totals["credit"] - totals["debit"]


class InsurancePaymentGuardTests(InsurancePaymentBase):
    def test_payment_without_authority_or_period_rejected(self):
        with self.assertRaisesMessage(ValueError, "الجهة"):
            self.pay(ACCRUED, authority="", period="")
        self.assertEqual(TreasuryTransaction.objects.count(), 0)

    def test_payment_over_month_accrual_rejected(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self.pay(ACCRUED + Decimal("1"))
        self.assertFalse(TreasuryTransaction.objects.exists())

    def test_payment_over_ledger_balance_rejected(self):
        # المرتبات تقول 1000 لكن الدفتر يحمل 500 فقط (قيد ناقص/يدوي).
        post_journal(
            company=self.company,
            entry_date=PAY_DATE,
            description="تخفيض التزام 2210",
            lines=[
                {
                    "account": get_or_create_account(self.company, "2210"),
                    "debit": Decimal("500"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "6200"),
                    "debit": Decimal("0"),
                    "credit": Decimal("500"),
                },
            ],
            source_type="test_adjust",
            source_id="2",
            created_by=self.admin,
            branch=self.branch,
        )
        with self.assertRaisesMessage(ValueError, "٢٢١٠"):
            self.pay(Decimal("800"))

    def test_partial_payments_allowed_until_month_settled(self):
        self.pay(Decimal("600"))
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self.pay(Decimal("500"))
        self.pay(Decimal("400"))
        with self.assertRaisesMessage(ValueError, "اتسدد بالكامل"):
            self.pay(Decimal("1"))
        self.assertEqual(self.payable_balance(), Decimal("0.00"))

    def test_unallocated_remaining_is_stored_and_visible(self):
        first = self.pay(Decimal("600"))
        self.assertEqual(first.insurance_unallocated, Decimal("400.00"))
        second = self.pay(Decimal("400"))
        self.assertEqual(second.insurance_unallocated, Decimal("0.00"))

    def test_insurance_fields_on_non_payable_payment_rejected(self):
        with self.assertRaisesMessage(ValueError, "٢٢١٠"):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind=TreasuryTransaction.Kind.PAYMENT,
                amount=Decimal("100"),
                transaction_date=PAY_DATE,
                description="مصروف عام",
                counterpart_account=get_or_create_account(self.company, "6000"),
                created_by=self.admin,
                branch=self.branch,
                insurance_authority=AUTHORITY,
                insurance_period=PERIOD,
            )

    def test_payment_requires_insurance_settle_permission(self):
        hr_user = make_user(self.company, self.branch, "hr-no-settle", "hr", self.roles)
        with self.assertRaises(PermissionDenied):
            self.pay(ACCRUED, user=hr_user)
        self.assertFalse(TreasuryTransaction.objects.exists())

    def test_payment_from_bank_and_cash_accounts(self):
        self.pay(Decimal("400"), account=self.bank)
        self.pay(Decimal("600"), account=self.cash)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 2)

    def test_reversal_frees_the_month_for_repayment(self):
        txn = self.pay(ACCRUED)
        reverse_treasury_transaction(txn, created_by=self.admin, from_document=True)
        # قيد العكس مؤرَّخ يوم العكس (reverse_journal)، ورصيد الالتزام يُقاس
        # بتاريخ الحركة: سداد جديد بنفس تاريخ الأصل يرى الالتزام مسدَّدًا
        # في ذلك التاريخ. المسار الواقعي: العكس اليوم والسداد الجديد اليوم.
        from core.clock import today as clock_today

        again = self.pay(ACCRUED, date=clock_today())
        self.assertEqual(again.insurance_period, PERIOD)
        self.assertEqual(again.insurance_unallocated, Decimal("0.00"))

    def test_company_with_branchless_accrual_can_pay(self):
        """شركة ترحّل ٢٢١٠ بلا سطر فرع: السقف يُقرأ على مستوى الشركة."""
        branchless = make_company(country="EG", currency="EGP", username="admin2")
        company, branch, admin, roles = branchless
        self.company, self.branch, self.admin, self.roles = company, branch, admin, roles
        self.employee = Employee.objects.create(
            company=company,
            branch=branch,
            code="EMP-INS-2",
            full_name_ar="موظف بلا فرع بالقيد",
            hire_date=datetime.date(2024, 1, 1),
            currency=company.currency,
            basic_salary=Decimal("10000"),
        )
        create_fiscal_year(company, 2026)
        self._posted_payroll()
        # قيد الالتزام بلا فرع (شركة قديمة/قيد يدوي) — لا سطر ولا رأس.
        post_journal(
            company=company,
            entry_date=PERIOD_START,
            description="ترحيل اشتراكات بلا فرع",
            lines=[
                {"account": get_or_create_account(company, "6200"), "debit": ACCRUED, "credit": Decimal("0")},
                {"account": get_or_create_account(company, "2210"), "debit": Decimal("0"), "credit": ACCRUED},
            ],
            source_type="test_payroll_insurance",
            source_id="3",
            created_by=admin,
        )
        self.cash = self._treasury("الصندوق", TreasuryAccount.Kind.CASH, "1000")
        txn = self.pay(ACCRUED)
        self.assertEqual(txn.insurance_unallocated, Decimal("0.00"))

    def test_two_branches_pay_from_company_total(self):
        """السقف على مستوى الشركة: الفرع B يسدد كامل نصيبه بعد سداد A."""
        from core.models import Branch

        other = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        other_employee = Employee.objects.create(
            company=self.company,
            branch=other,
            code="EMP-INS-B",
            full_name_ar="موظف فرع ب",
            hire_date=datetime.date(2024, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )
        cycle = PayrollCycle.objects.filter(company=self.company).first()
        # نتيجة المرتبات سجل لا يُعدَّل بعد الترحيل: نعيد الدورة «معتمدة»
        # لبناء نتيجة الفرع الثاني، ثم نرحّلها من جديد.
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=PayrollCycle.Status.APPROVED)
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=other_employee,
            branch=other,
            basic_salary_snapshot=Decimal("10000"),
            earnings_total=Decimal("10000"),
            employee_deductions_total=EMPLOYEE_SHARE,
            employer_share_total=EMPLOYER_SHARE,
            net_pay=Decimal("9400"),
            company_cost=Decimal("10400"),
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="INS-EMP",
            name_snapshot="اشتراكات التأمينات — الموظف",
            kind_snapshot="deduction",
            amount=EMPLOYEE_SHARE,
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="INS-EMPR",
            name_snapshot="اشتراكات التأمينات — صاحب العمل",
            kind_snapshot="employer_share",
            amount=EMPLOYER_SHARE,
        )
        PayrollCycle.objects.filter(pk=cycle.pk).update(status=PayrollCycle.Status.POSTED)
        # التزام إضافي ١٠٠٠ على ٢٢١٠ (إجمالي الشركة صار ٢٠٠٠)
        post_journal(
            company=self.company,
            entry_date=PERIOD_START,
            description="ترحيل اشتراكات فرع ب",
            lines=[
                {"account": get_or_create_account(self.company, "6200"), "debit": ACCRUED, "credit": Decimal("0")},
                {"account": get_or_create_account(self.company, "2210"), "debit": Decimal("0"), "credit": ACCRUED},
            ],
            source_type="test_payroll_insurance",
            source_id="4",
            created_by=self.admin,
            branch=other,
        )
        first = self.pay(Decimal("600"))
        self.assertEqual(first.insurance_unallocated, Decimal("1400.00"))
        second = self.pay(ACCRUED, branch=other)
        self.assertEqual(second.insurance_unallocated, Decimal("400.00"))
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self.pay(Decimal("500"), branch=other)

    def test_authority_variants_match_after_normalization(self):
        self.pay(ACCRUED, authority="  الهيئة القومية   للتأمين الاجتماعي ")
        with self.assertRaisesMessage(ValueError, "اتسدد بالكامل"):
            self.pay(Decimal("1"), authority="الهيئة القومية للتأمين الاجتماعى".replace("ى", "ي"))


class IssuedChequeInsuranceTests(InsurancePaymentBase):
    def _cheque(self):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-INS-1",
            bank_name="البنك الأهلي",
            amount=ACCRUED,
            issue_date=datetime.date(2026, 3, 1),
            due_date=datetime.date(2026, 3, 15),
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.admin,
            insurance_authority=AUTHORITY,
            insurance_period=PERIOD,
        )

    def test_issued_cheque_needs_no_supplier_when_insurance(self):
        cheque = self._cheque()
        self.assertIsNone(cheque.supplier)
        self.assertEqual(cheque.insurance_period, PERIOD)

    def test_clearing_insurance_cheque_debits_payable_and_credits_bank(self):
        cheque = self._cheque()
        clear_cheque(
            cheque,
            user=self.admin,
            treasury_account=self.bank,
            clear_date=datetime.date(2026, 3, 16),
            active_branch=None,
            confirm_negative_treasury=True,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        txn = TreasuryTransaction.objects.get(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(txn.counterpart_account.code, "2210")
        self.assertEqual(txn.insurance_period, PERIOD)
        self.assertEqual(txn.insurance_unallocated, Decimal("0.00"))
        self.assertEqual(self.payable_balance(), Decimal("0.00"))
        entry = txn.journal_entry
        self.assertEqual(entry.source_type, "cheque_insurance_settlement")

    def test_second_cheque_for_same_month_rejected_when_settled(self):
        first = self._cheque()
        clear_cheque(
            first,
            user=self.admin,
            treasury_account=self.bank,
            clear_date=datetime.date(2026, 3, 16),
            active_branch=None,
            confirm_negative_treasury=True,
        )
        second = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-INS-2",
            bank_name="البنك الأهلي",
            amount=Decimal("100"),
            issue_date=datetime.date(2026, 3, 1),
            due_date=datetime.date(2026, 3, 15),
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.admin,
            insurance_authority=AUTHORITY,
            insurance_period=PERIOD,
        )
        with self.assertRaisesMessage(ValueError, "اتسدد بالكامل"):
            clear_cheque(
                second,
                user=self.admin,
                treasury_account=self.bank,
                clear_date=datetime.date(2026, 3, 17),
                active_branch=None,
                confirm_negative_treasury=True,
            )
