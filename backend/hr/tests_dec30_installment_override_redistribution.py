"""٣٠ ديسمبر — تعديل قسط دورة واحدة ينقل الفرق لآخر قسط غير مسدد.

القاعدة المحمية هنا: مجموع (المسدد + المتبقي على كل الأقساط) = أصل السلفة
في أي لحظة. قبل الإصلاح كان `set_installment_override` يضع المبلغ الجديد على
القسط المستهدف ولا ينقل الفرق، فيبقى جزء من الأصل بلا قسط يحمله.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings

from hr.models import EmployeeLoan, LoanInstallment
from hr.services import money, record_loan_repayment, set_installment_override
from hr.tests import HrTestBase

TODAY = datetime.date(2026, 12, 1)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class InstallmentOverrideRedistributionTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("100000")
        self.employee = self._employee(code="E960", basic="30000", insured=False, insurance_wage="0")

    def _loan(self, count=2, principal="20000"):
        from hr.services import disburse_loan

        loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference=f"LOAN-OVR-{count}-{principal}",
            issue_date=TODAY,
            principal=Decimal(principal),
            installment_count=count,
            installment_amount=money(Decimal(principal) / count),
            outstanding_balance=Decimal(principal),
        )
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=TODAY)
        loan.refresh_from_db()
        return loan

    def _sum_due(self, loan):
        """مجموع (المسدد + المتبقي) على كل الأقساط غير الملغاة."""
        total = Decimal("0")
        for installment in loan.installments.exclude(status=LoanInstallment.Status.CANCELLED):
            total += min(money(installment.paid_amount), money(installment.effective_amount))
            total += max(Decimal("0"), money(installment.effective_amount - installment.paid_amount))
        return money(total)

    def test_override_moves_the_remainder_to_the_last_installment(self):
        loan = self._loan()
        first, last = list(loan.installments.order_by("due_date", "id"))
        set_installment_override(loan, installment=first, amount=Decimal("4000"), actor=self.user)

        first.refresh_from_db()
        last.refresh_from_db()
        self.assertEqual(money(first.effective_amount), Decimal("4000.00"))
        # ١٠٬٠٠٠ + (١٠٬٠٠٠ − ٦٬٠٠٠) = ١٦٬٠٠٠
        self.assertEqual(money(last.effective_amount), Decimal("16000.00"))
        self.assertEqual(self._sum_due(loan), Decimal("20000.00"))

        record_loan_repayment(
            loan,
            treasury_account=self.cash,
            amount=Decimal("16000"),
            actor=self.user,
            payment_date=datetime.date(2026, 12, 15),
        )
        loan.refresh_from_db()
        # سداد ١٦٬٠٠٠ يغطي القسط الأول (٤٬٠٠٠) و١٢٬٠٠٠ من الأخير ⇒ يتبقى
        # ٤٬٠٠٠. المهم إن الفرق ما اتبلعش: مجموع (مسدد + متبقي) = ٢٠٬٠٠٠.
        self.assertEqual(money(loan.outstanding_balance), Decimal("4000.00"))
        self.assertEqual(self._sum_due(loan), Decimal("20000.00"))
        record_loan_repayment(
            loan,
            treasury_account=self.cash,
            amount=Decimal("4000"),
            actor=self.user,
            payment_date=datetime.date(2026, 12, 20),
        )
        loan.refresh_from_db()
        self.assertEqual(money(loan.outstanding_balance), Decimal("0.00"))
        self.assertEqual(loan.status, EmployeeLoan.Status.SETTLED)
        self.assertEqual(self._sum_due(loan), Decimal("20000.00"))

    def test_override_on_the_last_installment_moves_the_remainder_backwards(self):
        loan = self._loan()
        first, last = list(loan.installments.order_by("due_date", "id"))
        set_installment_override(loan, installment=last, amount=Decimal("4000"), actor=self.user)

        first.refresh_from_db()
        last.refresh_from_db()
        self.assertEqual(money(last.effective_amount), Decimal("4000.00"))
        self.assertEqual(money(first.effective_amount), Decimal("16000.00"))
        self.assertEqual(self._sum_due(loan), Decimal("20000.00"))

    def test_override_refused_when_no_other_installment_can_absorb_the_difference(self):
        loan = self._loan()
        first, last = list(loan.installments.order_by("due_date", "id"))
        # القسط الأخير مسدد بالفعل: لا يوجد قسط غير مسدد يستوعب الفرق.
        last.status = LoanInstallment.Status.PAID
        last.paid_amount = last.effective_amount
        last.save(update_fields=("status", "paid_amount"))

        with self.assertRaises(ValidationError):
            set_installment_override(loan, installment=first, amount=Decimal("4000"), actor=self.user)

        first.refresh_from_db()
        self.assertEqual(money(first.effective_amount), Decimal("10000.00"))
        self.assertEqual(self._sum_due(loan), Decimal("20000.00"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class RepaymentAllocationGuardTests(HrTestBase):
    """سداد أكبر من الأقساط المتبقية يُرفض بدل ما يتبلع بصمت."""

    def setUp(self):
        super().setUp()
        self._fund("100000")
        self.employee = self._employee(code="E961", basic="30000", insured=False, insurance_wage="0")

    def test_repayment_bigger_than_open_installments_is_refused(self):
        from hr.services import disburse_loan

        loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-ALLOC-1",
            issue_date=TODAY,
            principal=Decimal("20000"),
            installment_count=2,
            installment_amount=Decimal("10000"),
            outstanding_balance=Decimal("20000"),
        )
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=TODAY)
        loan.refresh_from_db()
        first = loan.installments.order_by("due_date", "id").first()
        # القسط الأول مسدد بالكامل والباقي أُلغى: المتاح للتخصيص ٠ فقط.
        first.status = LoanInstallment.Status.PAID
        first.paid_amount = first.effective_amount
        first.save(update_fields=("status", "paid_amount"))
        loan.installments.exclude(pk=first.pk).update(status=LoanInstallment.Status.CANCELLED)
        loan.outstanding_balance = money(Decimal("20000") - first.effective_amount)
        loan.save(update_fields=("outstanding_balance",))

        with self.assertRaises(ValidationError):
            record_loan_repayment(
                loan,
                treasury_account=self.cash,
                amount=Decimal("5000"),
                actor=self.user,
                payment_date=datetime.date(2026, 12, 15),
            )
        loan.refresh_from_db()
        self.cash.refresh_from_db()
        # لا حركة خزينة ولا تغيير في الرصيد: العملية كلها اتلغت.
        self.assertEqual(money(loan.outstanding_balance), Decimal("10000.00"))
        self.assertEqual(self.cash.current_balance, Decimal("80000.00"))
