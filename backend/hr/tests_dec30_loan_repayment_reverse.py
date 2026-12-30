"""٣٠ ديسمبر — عكس سداد سلفة مباشر: الحركة والقيد والأقساط ورصيد الموظف يرجعوا.

سيناريو كامل على سلفة تُنشأ وتُصرف داخل التست: سداد كامل من الخزينة يقفل
السلفة (مسددة، رصيد صفر، أقساط مسددة)، ثم عكس السداد لازم يرجّع كل شيء:

- حركة الخزينة تُعكس بقيد عكسي (مدين 1150 / دائن الخزينة) والنقد يرجع.
- الأقساط ترجع مستحقة بلا مبلغ مدفوع ولا تاريخ سداد.
- رصيد السلفة يرجع كاملًا وحالتها ترجع «نشطة» بعد ما كانت «مسددة».
- السداد يوسم معكوسًا بمستند عكس مربوط، والعكس الثاني مرفوض.

تغطية قائمة بالفعل (لا تُعاد هنا): عكس سداد جزئي (رصيد/أستاذ/قسط أول)
في hr/tests_dec24_loan_freeze.py::test_reversing_a_repayment_restores_the_balance.
هذا الملف يغطي ما لم يكن مغطى: رجوع الحالة من «مسددة» إلى «نشطة»، قيد عكس
الخزينة نفسه، ومنع العكس المكرر.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalEntry, JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from hr.models import EmployeeLoan, LoanInstallment, LoanRepayment
from hr.services import disburse_loan, money
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction

DEC = "2026-12-01"


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanRepaymentReversalTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("100000")
        self.employee = self._employee(code="E950", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-REV-30",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("20000"),
            installment_count=2,
            installment_amount=Decimal("10000"),
            outstanding_balance=Decimal("20000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=datetime.date(2026, 12, 5))
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("80000.00"))
        self.assertEqual(self._posted_gl("1150"), Decimal("20000.00"))

    def _posted_gl(self, code):
        # الأرصدة في النظام تُحسب على EFFECTIVE_STATUSES (مرحّل + معكوس):
        # القيد الأصلي يبقى داخلًا وقيد العكس يلغيه. حصر الفلتر على POSTED
        # كان يستثني الأصل المعكوس فيعدّ العكس مرتين.
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=EFFECTIVE_STATUSES,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))

    def _repay(self, amount, date="2026-12-15"):
        return self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/repay/",
            {
                "treasury_account": self.cash.pk,
                "amount": str(amount),
                "payment_date": date,
                "notes": "سداد كامل من الموظف",
            },
            format="json",
        )

    def _reverse(self, repayment_id):
        return self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/reverse-repayment/",
            {"repayment": repayment_id},
            format="json",
        )

    def test_reversing_a_full_repayment_reopens_the_loan(self):
        resp = self._repay("20000")
        self.assertEqual(resp.status_code, 201, resp.content)
        repayment = LoanRepayment.objects.get(pk=resp.data["repayment"]["id"])
        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        # نقطة البداية: السلفة مسددة والنقد كامل والأقساط مسددة.
        self.assertEqual(self.loan.status, EmployeeLoan.Status.SETTLED)
        self.assertEqual(self.loan.outstanding_balance, Decimal("0.00"))
        self.assertEqual(self.cash.current_balance, Decimal("100000.00"))
        self.assertEqual(self._posted_gl("1150"), Decimal("0.00"))
        self.assertEqual(
            set(self.loan.installments.values_list("status", flat=True)),
            {LoanInstallment.Status.PAID},
        )
        self.assertIsNotNone(repayment.treasury_transaction_id)

        rev = self._reverse(repayment.pk)
        self.assertEqual(rev.status_code, 200, rev.content)

        self.loan.refresh_from_db()
        self.cash.refresh_from_db()
        repayment.refresh_from_db()

        # ١) حركة الخزينة: قبض السداد انعكس فخرج النقد تاني، والقيد العكسي
        #    على 1150 (مدين) والخزينة (دائن) موسوم بمصدر الحركة الأصلية.
        self.assertEqual(self.cash.current_balance, Decimal("80000.00"))
        self.assertIsNotNone(repayment.reversal_transaction_id)
        # `reversal_transaction` يشاور على الحركة **الأصلية** (قبض السداد)
        # ويوسمها «اتعكست» — `reverse_treasury_transaction` بترجّع الحركة
        # المقفولة بعد عكس قيدها ولا تُنشئ حركة خزينة جديدة. الحركة الواقعة
        # هي القيد العكسي نفسه، وبنلقاه بمصدره لا من الحركة.
        original = TreasuryTransaction.objects.get(pk=repayment.reversal_transaction_id)
        self.assertEqual(original.pk, repayment.treasury_transaction_id)
        self.assertEqual(original.kind, TreasuryTransaction.Kind.RECEIPT)
        self.assertEqual(money(original.amount), Decimal("20000.00"))
        entry = JournalEntry.objects.get(
            company=self.company,
            source_type="treasury_reversal",
            source_id=str(repayment.treasury_transaction_id),
        )
        lines = {(line.account.code, money(line.debit), money(line.credit)) for line in entry.lines.all()}
        self.assertEqual(
            lines,
            {
                ("1150", Decimal("20000.00"), Decimal("0.00")),
                ("1000", Decimal("0.00"), Decimal("20000.00")),
            },
        )
        self.assertEqual(self._posted_gl("1150"), Decimal("20000.00"))

        # ٢) الأقساط رجعت مستحقة بلا مدفوع ولا تاريخ سداد.
        installments = list(self.loan.installments.order_by("due_date"))
        self.assertEqual([item.status for item in installments], [LoanInstallment.Status.DUE] * 2)
        self.assertEqual([money(item.paid_amount) for item in installments], [Decimal("0.00")] * 2)
        self.assertIsNone(installments[0].paid_date)

        # ٣) رصيد السلفة كامل والحالة رجعت نشطة (لا تبقى «مسددة» بلا مال).
        self.assertEqual(self.loan.outstanding_balance, Decimal("20000.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.ACTIVE)
        # ٤) السداد موسوم معكوسًا.
        self.assertIsNotNone(repayment.reversed_at)

    def test_second_reversal_is_refused_and_money_does_not_move_twice(self):
        resp = self._repay("20000")
        self.assertEqual(resp.status_code, 201, resp.content)
        repayment_id = resp.data["repayment"]["id"]
        self.assertEqual(self._reverse(repayment_id).status_code, 200)
        self.cash.refresh_from_db()
        cash_after_reversal = self.cash.current_balance

        again = self._reverse(repayment_id)
        self.assertEqual(again.status_code, 400, again.content)

        self.cash.refresh_from_db()
        self.loan.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_after_reversal)
        self.assertEqual(self.loan.outstanding_balance, Decimal("20000.00"))
        # قيد عكس واحد فقط لحركة السداد.
        repayment = LoanRepayment.objects.get(pk=repayment_id)
        self.assertEqual(
            JournalEntry.objects.filter(
                company=self.company,
                source_type="treasury_reversal",
                source_id=str(repayment.treasury_transaction_id),
            ).count(),
            1,
        )
