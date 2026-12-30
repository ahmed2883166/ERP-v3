"""٣٠ ديسمبر — سداد تسوية نهاية الخدمة من الخزينة: القيد، إقفال الالتزام، ومنع التكرار.

السيناريو من أوله لآخره على شركة وموظف يُنشآن داخل التست: موظف يُنشأ،
تُنشأ له تسوية نهاية خدمة وتُرحَّل (دائن 2200 بالصافي)، ثم تُصرف من
الخزينة (مدين 2200 / دائن الخزينة). المطلوب إثباته:

- قيد الصرف على الحسابين الصحيحين ومتوازن، وحركة خزينة صرف بتاريخ التسوية.
- رصيد الخزينة نقص بالصافي بالضبط، والالتزام على 2200 أُقفل (صفر).
- التسوية انتهت «مصروفة» بمستند صرف مربوط بها.
- لا سداد مكرر: الصرف الثاني مرفوض والنقد لا يتحرك مرتين، والصرف قبل
  الترحيل مرفوض.

تغطية قائمة بالفعل (لا تُعاد هنا): فحص كفاية رصيد 2200 عند الصرف
(hr/tests_review_dec13_loans_eos.py::EosPayoutLiabilityTests)، تاريخ الصرف
الافتراضي (hr/tests_resignation_proration.py)، ونطاق الفرع
(hr/tests_branch_scope.py).
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import JournalEntry, JournalLine
from hr.models import EndOfServiceSettlement
from hr.services import available_liability_balance, money
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosSettlementPaymentTests(HrTestBase):
    def _posted_gl(self, code):
        """صافي مدين/دائن حساب من القيود المرحّلة وحدها."""
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=JournalEntry.Status.POSTED,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))

    def _retiring_employee(self, code="EOS1"):
        """موظف إحالة للمعاش: مكافأة نهاية الخدمة لها مبلغ فعلًا."""
        employee = self._employee(code=code, basic="30000", insured=False, insurance_wage="0", hire="2019-01-01")
        employee.birth_date = datetime.date(1960, 1, 1)
        employee.save(update_fields=["birth_date"])
        return employee

    def _posted_settlement(self, employee, termination="2027-01-01"):
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": termination,
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        posted = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return EndOfServiceSettlement.objects.get(pk=settlement_id)

    def _pay(self, settlement, **extra):
        body = {"treasury_account": self.cash.pk}
        body.update(extra)
        return self.client.post(f"/api/hr/eos-settlements/{settlement.pk}/pay/", body, format="json")

    def test_payment_closes_the_liability_and_moves_cash_once(self):
        employee = self._retiring_employee()
        self._fund("500000")
        settlement = self._posted_settlement(employee)
        net = money(settlement.net_amount)
        self.assertGreater(net, Decimal("0"))
        # الترحيل أنشأ الالتزام على 2200 بالصافي.
        self.assertEqual(available_liability_balance(self.company), net)
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance

        resp = self._pay(settlement)
        self.assertEqual(resp.status_code, 200, resp.content)

        settlement.refresh_from_db()
        self.cash.refresh_from_db()
        # ١) الحالة النهائية للمستند: مصروفة بمستند صرف مربوط.
        self.assertEqual(settlement.status, EndOfServiceSettlement.Status.PAID)
        self.assertIsNotNone(settlement.paid_at)
        txn = TreasuryTransaction.objects.get(pk=settlement.payment_transaction_id)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(money(txn.amount), net)
        self.assertEqual(txn.transaction_date, settlement.termination_date)
        self.assertEqual(txn.treasury_account_id, self.cash.pk)

        # ٢) القيد: مدين 2200 بالصافي / دائن الخزينة بالصافي، ومتوازن.
        entry = txn.journal_entry
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = {(line.account.code, money(line.debit), money(line.credit)) for line in entry.lines.all()}
        self.assertEqual(
            lines,
            {
                ("2200", net, Decimal("0.00")),
                ("1000", Decimal("0.00"), net),
            },
        )
        self.assertEqual(
            sum(line.debit for line in entry.lines.all()),
            sum(line.credit for line in entry.lines.all()),
        )

        # ٣) الأرصدة: النقد نقص بالصافي والالتزام أُقفل تمامًا.
        self.assertEqual(self.cash.current_balance, cash_before - net)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
        self.assertEqual(self._posted_gl("2200"), Decimal("0.00"))
        self.assertEqual(self._posted_gl("1000"), cash_before - net)

    def test_second_payment_is_refused_and_cash_moves_once(self):
        employee = self._retiring_employee(code="EOS2")
        self._fund("500000")
        settlement = self._posted_settlement(employee)
        self.assertEqual(self._pay(settlement).status_code, 200)
        self.cash.refresh_from_db()
        cash_after_first = self.cash.current_balance

        again = self._pay(settlement)
        self.assertEqual(again.status_code, 400, again.content)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_after_first)
        # حركة صرف واحدة فقط للتسوية، والالتزام ما زال مقفلًا على صفر.
        self.assertEqual(
            TreasuryTransaction.objects.filter(
                company=self.company,
                kind=TreasuryTransaction.Kind.PAYMENT,
                description__contains=employee.full_name_ar,
            ).count(),
            1,
        )
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))

    def test_payment_before_posting_is_refused(self):
        employee = self._retiring_employee(code="EOS3")
        self._fund("500000")
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2027-01-01",
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        draft = EndOfServiceSettlement.objects.get(pk=resp.data["id"])
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance

        paid = self._pay(draft)
        self.assertEqual(paid.status_code, 400, paid.content)

        draft.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(draft.status, EndOfServiceSettlement.Status.DRAFT)
        self.assertIsNone(draft.payment_transaction_id)
        self.assertEqual(self.cash.current_balance, cash_before)
