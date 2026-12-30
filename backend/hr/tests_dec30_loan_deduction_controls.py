"""٣٠ ديسمبر — ضوابط خصم السلفة من المرتب: فترة التجميد وإعادة الجدولة.

الجزء غير المغطى من ضوابط الخصم: سلفة تُجمَّد شهورًا ثم تُفك، والأقساط
التي فاتت أثناء التجميد. الكود يعيد جدولة الأقساط غير المسددة من أول
الشهر التالي لفك التجميد بلا أثر رجعي — فلا يخصم المرتب أقساط شهور
مضت كلها مرة واحدة، ولا يُقدَّم قسط عن تاريخه.

ويتحقق كذلك أن إعادة احتساب نفس الدورة لا تخصم القسط مرتين (سطر واحد
فقط، والمبلغ يُقيَّد مرة واحدة عند الترحيل).

تغطية قائمة بالفعل (لا تُعاد هنا) في hr/tests_dec24_loan_freeze.py:
تجميد السلفة يوقف الخصم، السداد المباشر، وفك التجميد في نفس الشهر،
وتعديل القسط الدائم وتعديل دورة واحدة. وتغطية «قسط واحد لا يُخصم في
دورتين» في hr/tests_review_dec13_loans_eos.py::LoanInstallmentDoubleCycleTests.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from hr.models import EmployeeLoan, LoanInstallment, PayrollResultLine
from hr.services import disburse_loan, money
from hr.tests import HrTestBase

MAR_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanFreezeRescheduleTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("100000")
        self.employee = self._employee(code="E960", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-FREEZE-30",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("3000"),
            installment_count=3,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("3000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=datetime.date(2026, 12, 5))
        self.loan.refresh_from_db()
        self.assertEqual(
            [item.due_date for item in self.loan.installments.order_by("due_date")],
            [datetime.date(2027, 1, 5), datetime.date(2027, 2, 5), datetime.date(2027, 3, 5)],
        )

    def _posted_gl(self, code):
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=JournalEntry.Status.POSTED,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))

    def _loan_lines(self, cycle_id):
        return PayrollResultLine.objects.filter(
            result__cycle_id=cycle_id,
            code_snapshot__startswith="LOAN-",
            display_only=False,
        )

    def test_unfreeze_after_two_months_shifts_the_whole_schedule_without_changing_amounts(self):
        frozen = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/freeze/",
            {"reason": "إجازة بدون أجر", "frozen_at": "2026-12-10"},
            format="json",
        )
        self.assertEqual(frozen.status_code, 200, frozen.content)
        self.loan.refresh_from_db()
        self.assertTrue(self.loan.is_frozen)
        # التجميد يوقف الخصم ولا يمسّ الدين.
        self.assertEqual(self.loan.outstanding_balance, Decimal("3000.00"))

        unfrozen = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/unfreeze/",
            {"unfrozen_at": "2027-02-20"},
            format="json",
        )
        self.assertEqual(unfrozen.status_code, 200, unfrozen.content)
        self.loan.refresh_from_db()
        self.assertFalse(self.loan.is_frozen)
        self.assertEqual(self.loan.unfrozen_at, datetime.date(2027, 2, 20))

        installments = list(self.loan.installments.order_by("due_date"))
        # الأقساط الثلاثة انزاحت لتبدأ من أول الشهر التالي لفك التجميد،
        # بلا تغيير في العدد ولا في المبالغ ولا في الرصيد.
        self.assertEqual(
            [item.due_date for item in installments],
            [
                datetime.date(2027, 3, 1),
                datetime.date(2027, 4, 1),
                datetime.date(2027, 5, 1),
            ],
        )
        self.assertEqual([money(item.amount) for item in installments], [Decimal("1000.00")] * 3)
        self.assertEqual(sum(money(item.amount) for item in installments), Decimal("3000.00"))
        self.assertEqual(self.loan.outstanding_balance, Decimal("3000.00"))

    def test_cycle_after_unfreeze_deducts_one_installment_and_recalculation_does_not_double_it(self):
        self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/freeze/",
            {"reason": "إجازة بدون أجر", "frozen_at": "2026-12-10"},
            format="json",
        )
        self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/unfreeze/",
            {"unfrozen_at": "2027-02-20"},
            format="json",
        )

        cycle_id = self._cycle(period=MAR_2027, payment="2027-04-05")
        self._run_cycle_to(cycle_id, "calculated")
        lines = self._loan_lines(cycle_id)
        self.assertEqual(lines.count(), 1)
        self.assertEqual(money(lines.first().amount), Decimal("1000.00"))

        # إعادة احتساب نفس الدورة لا تضيف سطرًا ثانيًا للقسط نفسه.
        self._run_cycle_to(cycle_id, "calculated")
        again = self._loan_lines(cycle_id)
        self.assertEqual(again.count(), 1)
        self.assertEqual(money(again.first().amount), Decimal("1000.00"))

        # الترحيل يقيّد القسط مرة واحدة: 1150 ينقص ١٬٠٠٠ لا ٢٬٠٠٠.
        self._run_cycle_to(cycle_id, "posted")
        self.loan.refresh_from_db()
        self.assertEqual(self._posted_gl("1150"), Decimal("2000.00"))
        self.assertEqual(self.loan.outstanding_balance, Decimal("2000.00"))
        paid = self.loan.installments.order_by("due_date").first()
        self.assertEqual(paid.status, LoanInstallment.Status.PAID)
        self.assertEqual(money(paid.paid_amount), Decimal("1000.00"))
