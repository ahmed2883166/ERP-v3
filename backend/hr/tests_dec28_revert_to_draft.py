"""إرجاع دورة المرتبات لمسودة للتعديل (٢٨ ديسمبر ٢٠٢٦).

أحمد: «عملت احتساب المرتبات، مفيش خانة أرجّعها مسودة للتعديل» — وبعدها:
«طالما لم تصرف من الخزينة».

القاعدة: **الصرف** هو الفيصل لا الترحيل.
- بلا صرف: الرجوع مسموح ولو القيد مرحّل — قيد عكسي، مسح النتائج، مسودة،
  وأثر في سجل التدقيق.
- بعد الصرف (كلي أو جزئي): مرفوض برسالة صريحة.
"""

from accounting.services import get_account
from decimal import Decimal

from accounting.models import JournalEntry
from audit.models import AuditLog
from hr.models import PayrollCycle, PayrollResult, PayrollResultLine
from hr.tests import HrTestBase


class RevertToDraftTests(HrTestBase):
    def _revert(self, cycle_id):
        return self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/revert-to-draft/")

    def _audit_event(self, cycle_id):
        entry = AuditLog.objects.filter(resource_type="payroll_cycle", object_id=cycle_id).order_by("-id").first()
        self.assertIsNotNone(entry)
        return entry

    def test_calculated_cycle_reverts_to_draft_and_clears_results(self):
        """محسوبة بلا ترحيل: رجوع مباشر + مسح السطور + أثر تدقيق."""
        employee = self._employee(code="E001")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        self.assertTrue(PayrollResult.objects.filter(cycle_id=cycle_id, employee=employee).exists())
        self.assertTrue(PayrollResultLine.objects.filter(result__cycle_id=cycle_id).exists())

        resp = self._revert(cycle_id)

        self.assertEqual(resp.status_code, 200, resp.content)
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        self.assertEqual(cycle.status, PayrollCycle.Status.DRAFT)
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id).exists())
        self.assertFalse(PayrollResultLine.objects.filter(result__cycle_id=cycle_id).exists())
        details = self._audit_event(cycle_id).details
        self.assertEqual(details["event"], "payroll_reverted_to_draft")
        self.assertEqual(details["from_status"], PayrollCycle.Status.CALCULATED)
        self.assertFalse(details["posting_reversed"])
        self.assertEqual(details["results_deleted"], 1)

    def test_posted_cycle_reverts_with_a_reversal_entry(self):
        """مرحّلة بلا صرف: قيد عكسي ثم مسودة — الترحيل مش مانع."""
        employee = self._employee(code="E001")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        self.assertTrue(cycle.postings.filter(is_current=True).exists())
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        resp = self._revert(cycle_id)

        self.assertEqual(resp.status_code, 200, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.DRAFT)
        self.assertFalse(cycle.postings.filter(is_current=True).exists())
        # قيد عكسي واحد لكل ترحيل فرع.
        self.assertGreater(JournalEntry.objects.filter(company=self.company).count(), entries_before)
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id, employee=employee).exists())
        details = self._audit_event(cycle_id).details
        self.assertTrue(details["posting_reversed"])

    def test_paid_cycle_is_refused_with_a_clear_reason(self):
        """مصروفة من الخزينة: ممنوع — الرسالة تسمّي السبب والعلاج."""
        self._employee(code="E001")
        self._fund("500000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        pay = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(pay.status_code, 200, pay.content)

        resp = self._revert(cycle_id)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اتصرف من الخزينة", str(resp.json()))
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        self.assertEqual(cycle.status, PayrollCycle.Status.PAID)
        self.assertTrue(PayrollResult.objects.filter(cycle_id=cycle_id).exists())

    def test_partial_payment_blocks_the_revert(self):
        """صرف جزئي (فرع واحد اتصرف) يكفي للمنع — الصرف هو الفيصل."""
        employee = self._employee(code="E001")
        self._fund("500000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        posting = cycle.postings.get(is_current=True)
        # صرف جزئي: حركة خزينة على الترحيل بلا عكس، والدورة لم تصبح «مصروفة».
        from treasury.models import TreasuryTransaction

        posting.payment_treasury_transaction = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("1.00"),
            transaction_date=cycle.payment_date,
            description="صرف جزئي تجريبي",
            # الحركة يدوية: الحساب المقابل إلزامي (NOT NULL).
            counterpart_account=get_account(self.company, "2100"),
        )
        posting.save(update_fields=("payment_treasury_transaction",))

        resp = self._revert(cycle_id)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اتصرف من الخزينة", str(resp.json()))
        self.assertTrue(PayrollResult.objects.filter(cycle_id=cycle_id, employee=employee).exists())

    def test_draft_cycle_cannot_be_reverted_again(self):
        self._employee(code="E001")
        cycle_id = self._cycle()
        resp = self._revert(cycle_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسودة بالفعل", str(resp.json()))

    def test_revert_requires_payroll_post_permission(self):
        """الصلاحية نفسها اللي بتعمل الاحتساب، لا صلاحية أعلى."""
        self._employee(code="E001")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        from permissions.models import Role

        role = Role.objects.create(company=self.company, code="hr_view_only", name_ar="عرض فقط")
        user = self._client_user(role)
        self.client.force_authenticate(user=user)
        resp = self._revert(cycle_id)
        self.assertEqual(resp.status_code, 403, resp.content)

    def _client_user(self, role):
        from core.models import User
        from permissions.services import assign_role

        user = User.objects.create_user(
            username="hr_view_only_user", password="x", role=User.Role.HR, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, self.branch)
        return user
