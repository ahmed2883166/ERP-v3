"""٢٤ ديسمبر — تجميد خصم السلفة من المرتب وسدادها المباشر خارج المرتب.

طلب المالك: «ممكن تضيف في السلفة خانة تجميد لأن ممكن الموظف يسددها مباشر
بره المرتب» — فالسلفة المجمّدة لا يخصمها المرتب، والسداد المباشر يقفل من
رصيدها (1150) لا إيرادًا، وفك التجميد يعيد الخصم من الشهر التالي بلا أثر
رجعي.
"""

import datetime
from decimal import Decimal

from accounting.services import effective_journal_lines, get_account
from django.db.models import Sum
from hr.models import EmployeeLoan, LoanInstallment, LoanRepayment
from hr.services import disburse_loan
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction

DEC_2026 = ("2026-12-01", "2026-12-31")
JAN_2027 = ("2027-01-01", "2027-01-31")


class LoanFreezeTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund()
        self.employee = self._employee(code="E992", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-FREEZE",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("20000"),
            installment_count=2,
            installment_amount=Decimal("10000"),
            outstanding_balance=Decimal("20000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=datetime.date(2026, 12, 5))

    # ————— أدوات —————
    def _loan_lines(self, cycle_id):
        from hr.models import PayrollResultLine

        return PayrollResultLine.objects.filter(
            result__cycle_id=cycle_id, code_snapshot__startswith="LOAN-", display_only=False
        )

    def _run(self, period=JAN_2027, payment="2027-02-05"):
        cycle_id = self._cycle(period=period, payment=payment)
        self._run_cycle_to(cycle_id, "calculated")
        return cycle_id

    def _ledger_net(self, code="1150", source_id=None):
        """صافي مدين/دائن حساب على حركات الخزينة (أو حركة بعينها).

        حركة صرف السلفة نفسها مدينة 1150، فتُستثنى بمصدر الحركة عند قياس
        أثر السداد وحده.
        """
        account = get_account(self.company, code)
        lines = effective_journal_lines(self.company).filter(account=account)
        if source_id is not None:
            lines = lines.filter(entry__source_id=str(source_id))
        agg = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _freeze(self, reason="سددها نقدًا خارج المرتب", frozen_at="2026-12-10"):
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/freeze/",
            {"reason": reason, "frozen_at": frozen_at},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.loan.refresh_from_db()
        return resp

    def _repay(self, amount, date="2026-12-15"):
        return self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/repay/",
            {
                "treasury_account": self.cash.pk,
                "amount": str(amount),
                "payment_date": date,
                "notes": "سداد نقدي من الموظف",
            },
            format="json",
        )

    # ————— ١) سلفة مفتوحة تُخصم —————
    def test_open_loan_is_deducted_by_the_cycle(self):
        cycle_id = self._run()
        lines = self._loan_lines(cycle_id)
        self.assertEqual(lines.count(), 1)
        self.assertEqual(lines.first().amount, Decimal("10000.00"))

    # ————— ٢) سلفة مجمّدة لا تُخصم ولا تظهر خطأ —————
    def test_frozen_loan_is_not_deducted_and_raises_no_error(self):
        self._freeze()
        self.assertTrue(self.loan.is_frozen)
        self.assertEqual(self.loan.frozen_reason, "سددها نقدًا خارج المرتب")
        cycle_id = self._run()
        self.assertEqual(self._loan_lines(cycle_id).count(), 0)
        # الرصيد قائم: التجميد أوقف الخصم لا الدين.
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_balance, Decimal("20000.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.ACTIVE)

    # ————— ٣) سداد مباشر: يقفل الرصيد على 1150 لا إيراد —————
    def test_direct_repayment_reduces_the_balance_and_credits_the_loan_account(self):
        self._freeze()
        resp = self._repay("8000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_balance, Decimal("12000.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.ACTIVE)
        repayment = LoanRepayment.objects.get(pk=resp.data["repayment"]["id"])
        self.assertEqual(repayment.amount, Decimal("8000.00"))
        txn = TreasuryTransaction.objects.get(pk=repayment.treasury_transaction_id)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.RECEIPT)
        # رصيد 1150 بعد السداد = الأصل − المسدد (مدين الصرف ٢٠٬٠٠٠، دائن السداد ٨٬٠٠٠).
        self.assertEqual(self._ledger_net("1150"), Decimal("12000.00"))
        # لا إيراد: حساب الإيراد لم يُلمس.
        revenue = effective_journal_lines(self.company).filter(account__code__startswith="4")
        self.assertFalse(revenue.exists())
        # القسط الأول صار مسددًا (٨٠٠٠ من ١٠٠٠٠) والثاني لم يُمسّ.
        first, second = self.loan.installments.order_by("due_date")
        self.assertEqual(first.paid_amount, Decimal("8000.00"))
        self.assertEqual(first.status, LoanInstallment.Status.PARTIAL)
        self.assertEqual(second.paid_amount, Decimal("0.00"))

    # ————— ٤) سلفة مسددة بالكامل لا تُخصم تاني —————
    def test_fully_settled_loan_is_never_deducted_again(self):
        resp = self._repay("20000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_balance, Decimal("0.00"))
        self.assertEqual(self.loan.status, EmployeeLoan.Status.SETTLED)
        cycle_id = self._run()
        self.assertEqual(self._loan_lines(cycle_id).count(), 0)
        # سداد أكبر من الرصيد مرفوض.
        again = self._repay("1000")
        self.assertEqual(again.status_code, 400)

    # ————— ٥) فك التجميد: الخصم من الشهر التالي بلا أثر رجعي —————
    def test_unfreeze_resumes_next_month_without_retroactive_deduction(self):
        self._freeze(frozen_at="2026-12-05")
        dec_cycle = self._run(period=DEC_2026, payment="2027-01-05")
        self.assertEqual(self._loan_lines(dec_cycle).count(), 0)
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/unfreeze/",
            {"unfrozen_at": "2026-12-20"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.loan.refresh_from_db()
        self.assertFalse(self.loan.is_frozen)
        self.assertEqual(self.loan.unfrozen_at, datetime.date(2026, 12, 20))
        # دورة ديسمبر المجمّدة لم تتغيّر: لا خصم رجعي.
        self.assertEqual(self._loan_lines(dec_cycle).count(), 0)
        # يناير يخصم قسطًا واحدًا فقط.
        jan_cycle = self._run(period=JAN_2027, payment="2027-02-05")
        lines = self._loan_lines(jan_cycle)
        self.assertEqual(lines.count(), 1)
        self.assertEqual(lines.first().amount, Decimal("10000.00"))

    # ————— ٦) عكس السداد يردّ الرصيد والأقساط والحركة —————
    def test_reversing_a_repayment_restores_the_balance(self):
        resp = self._repay("5000")
        self.assertEqual(resp.status_code, 201, resp.content)
        repayment_id = resp.data["repayment"]["id"]
        self.assertTrue(LoanRepayment.objects.filter(pk=repayment_id).exists())
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_balance, Decimal("15000.00"))
        rev = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/reverse-repayment/",
            {"repayment": repayment_id},
            format="json",
        )
        self.assertEqual(rev.status_code, 200, rev.content)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_balance, Decimal("20000.00"))
        self.assertEqual(self._ledger_net("1150"), Decimal("20000.00"))
        self.assertEqual(self.loan.installments.order_by("due_date").first().paid_amount, Decimal("0.00"))

    # ————— ٧) حركة السداد تُعكس من شاشة السلفة لا من الخزينة —————
    def test_repayment_transaction_is_document_owned(self):
        from treasury.services import treasury_transaction_owner_screen

        resp = self._repay("5000")
        self.assertEqual(resp.status_code, 201, resp.content)
        repayment = LoanRepayment.objects.get(pk=resp.data["repayment"]["id"])
        self.assertIsNotNone(treasury_transaction_owner_screen(repayment.treasury_transaction))


class LoanInstallmentEditTests(HrTestBase):
    """متطلبات المالك ٢٤/١٢: تعديل القسط الدائم · تعديل دورة واحدة · سقف الرصيد."""

    def setUp(self):
        super().setUp()
        self._fund()
        self.employee = self._employee(code="E993", basic="30000", insured=False, insurance_wage="0")
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            company=self.company,
            reference="LOAN-EDIT",
            issue_date=datetime.date(2027, 12, 1),
            principal=Decimal("20000"),
            installment_count=2,
            installment_amount=Decimal("10000"),
            outstanding_balance=Decimal("20000"),
            receivable_account=get_account(self.company, "1150"),
        )
        # ساعة HR ثابتة على 2027-12-31: السلفة تُصرف قريبًا منها حتى تكون
        # أقساطها في المستقبل، و«الشهر التالي» = 2028-01-01.
        disburse_loan(self.loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 12, 5))

    def _installments(self):
        return list(self.loan.installments.order_by("due_date", "id"))

    def test_permanent_change_applies_from_next_month_and_last_absorbs_remainder(self):
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/installment-plan/",
            {"amount": "6000", "reason": "اتفقنا على قسط أقل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        first, last = self._installments()
        self.assertEqual(first.amount, Decimal("6000.00"))
        self.assertEqual(last.amount, Decimal("14000.00"))
        self.assertEqual(first.amount + last.amount, Decimal("20000.00"))

    def test_permanent_change_rejects_retroactive_effective_date(self):
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/installment-plan/",
            {"amount": "6000", "effective_from": "2027-12-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("الشهر التالي", resp.content.decode())

    def test_cycle_override_is_capped_by_remaining_balance(self):
        first = self._installments()[0]
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/cycle-override/",
            {"installment": first.pk, "amount": "25000", "reason": "دفع زيادة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("20000", resp.content.decode())
        first.refresh_from_db()
        self.assertIsNone(first.override_amount)

    def test_cycle_override_affects_one_cycle_only(self):
        first, second = self._installments()
        resp = self.client.post(
            f"/api/hr/employee-loans/{self.loan.pk}/cycle-override/",
            {"installment": first.pk, "amount": "4000", "reason": "الشهر دا هيدفع ٤٠٠٠"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.override_amount, Decimal("4000.00"))
        self.assertEqual(first.amount, Decimal("10000.00"))
        self.assertIsNone(second.override_amount)
        cycle_id = self._cycle(period=("2028-01-01", "2028-01-31"), payment="2028-02-05")
        self._run_cycle_to(cycle_id, "calculated")
        from hr.models import PayrollResultLine

        lines = PayrollResultLine.objects.filter(
            result__cycle_id=cycle_id, code_snapshot__startswith="LOAN-", display_only=False
        )
        self.assertEqual(lines.count(), 1)
        self.assertEqual(lines.first().amount, Decimal("4000.00"))
