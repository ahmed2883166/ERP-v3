"""٣١ ديسمبر — دورة كاملة على قسط معدّل ٦٠٠: سداد ← تسوية ← عكس.

القاعدة المحمية: تعديل قسط دورة واحدة لا يخسّر جنيهًا من أصل السلفة، ولا
يترك قسطًا بلا غطاء. السيناريو يمشي على مسار الخزينة كاملًا لأن الرقم هنا
فلوس لا اختبار وحدة: ٣ أقساط × ١٠٠٠ على سلفة ٣٠٠٠، القسط الأول يتعدّل إلى
٦٠٠ فينتقل فرق ٤٠٠ إلى آخر قسط غير مسدد (١٤٠٠)، ثم سداد ٦٠٠، ثم تسوية
الباقي ٢٤٠٠ فتُقفل السلفة، ثم عكس السداد الأخير فيرجع كل شيء.

الإثبات في كل خطوة: رصيد الخزينة، حركة الخزينة المقابلة، القيدان
(الأصلي والعكسي) في الأستاذ، ومجموع التقارير (قبض − صرف = صافي الحركة)،
ومجموع الأقساط = أصل السلفة، ومنع العكس الثاني.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalEntry, JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from hr.models import EmployeeLoan, LoanInstallment
from hr.services import (
    assert_loan_consistent,
    disburse_loan,
    money,
    record_loan_repayment,
    reverse_loan_repayment,
    set_installment_override,
)
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction

ISSUE = datetime.date(2026, 12, 1)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class OverrideSixHundredCycleTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("100000")
        self.employee = self._employee(code="E961", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-OVR-600",
            issue_date=ISSUE,
            principal=Decimal("3000"),
            installment_count=3,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("3000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=ISSUE)
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("97000.00"))

    # ---- أدوات الإثبات -------------------------------------------------

    def _posted_gl(self, code):
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=EFFECTIVE_STATUSES,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))

    def _treasury_totals(self):
        receipts = money(
            TreasuryTransaction.objects.filter(
                company=self.company,
                treasury_account=self.cash,
                kind=TreasuryTransaction.Kind.RECEIPT,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0")
        )
        payments = money(
            TreasuryTransaction.objects.filter(
                company=self.company,
                treasury_account=self.cash,
                kind=TreasuryTransaction.Kind.PAYMENT,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0")
        )
        return receipts, payments

    def _sum_due(self):
        total = Decimal("0")
        for installment in self.loan.installments.exclude(status=LoanInstallment.Status.CANCELLED):
            total += min(money(installment.paid_amount), money(installment.effective_amount))
            total += max(Decimal("0"), money(installment.effective_amount - installment.paid_amount))
        return money(total)

    def _installments(self):
        return list(self.loan.installments.order_by("due_date", "id"))

    # ---- السيناريو -----------------------------------------------------

    def test_override_600_then_repay_then_settle_then_reverse(self):
        first, second, third = self._installments()

        # (١) تعديل قسط الدورة الأولى إلى ٦٠٠: الفرق ٤٠٠ ينتقل لآخر قسط.
        set_installment_override(self.loan, installment=first, amount=Decimal("600"), actor=self.user)
        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual(money(first.effective_amount), Decimal("600.00"))
        self.assertEqual(money(second.effective_amount), Decimal("1000.00"), "القسط الوسط لا يتغيّر")
        self.assertEqual(money(third.effective_amount), Decimal("1400.00"))
        self.assertEqual(self._sum_due(), Decimal("3000.00"), "مجموع الأقساط = أصل السلفة")
        assert_loan_consistent(self.loan)

        # (٢) سداد ٦٠٠: يقع كله على القسط المعدّل ولا يلمس غيره.
        cash_before = self.cash.current_balance
        repayment_one = record_loan_repayment(
            self.loan,
            treasury_account=self.cash,
            amount=Decimal("600"),
            payment_date=datetime.date(2026, 12, 15),
            actor=self.user,
        )
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(money(self.cash.current_balance - cash_before), Decimal("600.00"))
        self.assertEqual(first.status, LoanInstallment.Status.PAID)
        self.assertEqual(money(first.paid_amount), Decimal("600.00"))
        self.assertEqual(repayment_one.allocation, [{"installment_id": first.pk, "amount": "600.00"}])
        self.assertEqual(money(self.loan.outstanding_balance), Decimal("2400.00"))
        self.assertEqual(self._sum_due(), Decimal("3000.00"))
        assert_loan_consistent(self.loan)

        # (٣) تسوية الباقي ٢٤٠٠: تُقفل السلفة وكل الأقساط مسددة.
        cash_before = self.cash.current_balance
        repayment_two = record_loan_repayment(
            self.loan,
            treasury_account=self.cash,
            amount=Decimal("2400"),
            payment_date=datetime.date(2026, 12, 20),
            actor=self.user,
        )
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(money(self.cash.current_balance - cash_before), Decimal("2400.00"))
        self.assertEqual(money(self.loan.outstanding_balance), Decimal("0.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.SETTLED)
        self.assertEqual(
            set(self.loan.installments.values_list("status", flat=True)),
            {LoanInstallment.Status.PAID},
        )
        self.assertEqual(self._sum_due(), Decimal("3000.00"))
        # الخزينة رجعت لأصلها: ١٠٠٬٠٠٠ مدفوعة − ٣٬٠٠٠ صرف سلفة + ٣٬٠٠٠ تحصيل.
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        receipts, payments = self._treasury_totals()
        # التمويل ١٠٠٬٠٠٠ قبض + تحصيل ٣٬٠٠٠؛ الصرف ٣٬٠٠٠ سلفة.
        self.assertEqual(receipts, Decimal("103000.00"))
        self.assertEqual(payments, Decimal("3000.00"))
        self.assertEqual(receipts - payments, Decimal("100000.00"), "قبض − صرف = صافي الحركة")
        self.assertEqual(money(receipts - payments), money(self.cash.current_balance))
        self.assertEqual(self._posted_gl("1150"), Decimal("0.00"), "رصيد السلفة في الأستاذ صفر بعد التسوية")

        # (٤) عكس السداد الأخير: حركة خزينة مقابلة + قيد عكسي + إعادة فتح.
        original_txn = repayment_two.treasury_transaction
        original_entry = JournalEntry.objects.get(pk=original_txn.journal_entry_id)
        cash_before = self.cash.current_balance
        reverse_loan_repayment(repayment_two, actor=self.user)
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        repayment_two.refresh_from_db()

        self.assertEqual(money(self.cash.current_balance - cash_before), Decimal("-2400.00"))
        self.assertEqual(self.cash.current_balance, Decimal("97600.00"))
        self.assertEqual(money(self.loan.outstanding_balance), Decimal("2400.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.ACTIVE, "السلفة ترجع نشطة")
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual(second.status, LoanInstallment.Status.DUE)
        self.assertEqual(third.status, LoanInstallment.Status.DUE)
        self.assertEqual(self._sum_due(), Decimal("3000.00"))
        self.assertEqual(money(self._posted_gl("1150")), Decimal("2400.00"))
        assert_loan_consistent(self.loan)

        # الحركة المقابلة: صف خزينة مستقل بالنوع المعاكس، لا إشارة للأصل.
        self.assertIsNotNone(repayment_two.reversal_transaction_id)
        reversal = TreasuryTransaction.objects.get(pk=repayment_two.reversal_transaction_id)
        self.assertNotEqual(reversal.pk, original_txn.pk)
        self.assertEqual(reversal.kind, TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(money(reversal.amount), Decimal("2400.00"))
        self.assertEqual(reversal.treasury_account_id, self.cash.pk)

        # القيدان: الأصلي مرحّل، والعكسي مرحّل وموسوم بمصدر الحركة الأصلية.
        original_entry.refresh_from_db()
        self.assertEqual(original_entry.status, JournalEntry.Status.POSTED)
        reversal_entry = JournalEntry.objects.get(pk=reversal.journal_entry_id)
        self.assertEqual(reversal_entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(reversal_entry.source_type, "treasury_reversal")
        self.assertEqual(reversal_entry.source_id, str(original_txn.pk))

        # التقارير بعد العكس: قبض ٣٬٠٠٠ − صرف ٥٬٤٠٠ = ‎−٢٬٤٠٠، وهو فرق الرصيد.
        receipts, payments = self._treasury_totals()
        self.assertEqual(receipts, Decimal("103000.00"))
        self.assertEqual(payments, Decimal("5400.00"))
        self.assertEqual(money(receipts - payments), Decimal("97600.00"))
        self.assertEqual(money(receipts - payments), money(self.cash.current_balance))

        # (٥) منع العكس الثاني.
        with self.assertRaisesMessage(ValidationError, "معكوس بالفعل"):
            reverse_loan_repayment(repayment_two, actor=self.user)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("97600.00"), "العكس المرفوض ما لمسش الخزينة")
