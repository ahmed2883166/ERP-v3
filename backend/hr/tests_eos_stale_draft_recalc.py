"""مسودة تسوية قديمة (قبل عمود loan_carryover) تترفض — والمسار الصريح لإصلاحها.

الهجرة 0022 أضافت `loan_carryover` بقيمة صفر، فمسودة قديمة لموظف عليه سلفة
أكبر من مستحقاته تحمل 0 بدل المديونية الحقيقية، وفحص «اللقطات لا تطابق
مدخلاتها» يرفض ترحيلها. رسالة الرفض تقول «أعد احتساب المسودة»، وكان
تغيير أي مدخل من مدخلات المبلغ هو الطريق الوحيد لذلك.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeLoan, EndOfServiceSettlement
from hr.services import create_eos_settlement, post_eos_settlement
from hr.tests import HrTestBase

END = datetime.date(2026, 12, 31)


class StaleDraftTests(HrTestBase):
    def _employee_with_big_loan(self, code):
        employee = self._employee(code=code, basic="10000", insurance_wage="10000", hire="2018-01-01")
        employee.hire_date = datetime.date(2018, 1, 1)
        employee.termination_date = END
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["hire_date", "termination_date", "employment_status"])
        EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference=f"LOAN-{code}",
            issue_date=datetime.date(2018, 2, 1),
            principal=Decimal("200000"),
            installment_count=10,
            installment_amount=Decimal("20000"),
            outstanding_balance=Decimal("200000"),
            status=EmployeeLoan.Status.ACTIVE,
            disbursed_at=datetime.datetime(2018, 2, 5, 10, 0),
        )
        return employee

    def _stale_draft(self, code):
        employee = self._employee_with_big_loan(code)
        settlement = create_eos_settlement(employee, termination_date=END, reason="termination", actor=self.user)
        # حالة قاعدة اترقّت من 0021: العمود الجديد صفر والمديونية الحقيقية موجبة.
        EndOfServiceSettlement.objects.filter(pk=settlement.pk).update(loan_carryover=Decimal("0"))
        settlement.refresh_from_db()
        self.assertGreater(settlement.loan_deduction, 0)
        return settlement

    def test_stale_draft_is_refused_until_recalculated(self):
        settlement = self._stale_draft("SD1")
        with self.assertRaisesMessage(Exception, "أعد احتساب"):
            post_eos_settlement(settlement.pk, actor=self.user)

    def test_explicit_recalculate_makes_it_postable(self):
        settlement = self._stale_draft("SD2")
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement.pk}/recalculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement.refresh_from_db()
        self.assertGreater(settlement.loan_carryover, 0)
        post_eos_settlement(settlement.pk, actor=self.user)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, EndOfServiceSettlement.Status.POSTED)

    def test_notes_patch_alone_does_not_hide_the_drift(self):
        settlement = self._stale_draft("SD3")
        resp = self.client.patch(f"/api/hr/eos-settlements/{settlement.pk}/", {"notes": "ملاحظة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.loan_carryover, Decimal("0"))
        refused = self.client.post(f"/api/hr/eos-settlements/{settlement.pk}/post/", {}, format="json")
        self.assertEqual(refused.status_code, 400)


class BackfillMigrationTests(HrTestBase):
    """الهجرة 0034 تعبّئ المديونية للمسودات القديمة وحدها."""

    def test_backfill_fills_draft_and_leaves_posted_rows(self):
        from importlib import import_module

        from django.apps import apps as real_apps

        from hr.models import EmployeeLoan, EndOfServiceSettlement

        employee = self._employee(code="BF1", basic="10000", insurance_wage="10000", hire="2018-01-01")
        employee.hire_date = datetime.date(2018, 1, 1)
        employee.termination_date = END
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["hire_date", "termination_date", "employment_status"])
        EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LOAN-BF1",
            issue_date=datetime.date(2018, 2, 1),
            principal=Decimal("200000"),
            installment_count=10,
            installment_amount=Decimal("20000"),
            outstanding_balance=Decimal("200000"),
            status=EmployeeLoan.Status.ACTIVE,
            disbursed_at=datetime.datetime(2018, 2, 5, 10, 0),
        )
        draft = create_eos_settlement(employee, termination_date=END, reason="termination", actor=self.user)
        EndOfServiceSettlement.objects.filter(pk=draft.pk).update(loan_carryover=Decimal("0"))

        module = import_module("hr.migrations.0034_backfill_draft_eos_loan_carryover")
        module.backfill(real_apps, None)

        draft.refresh_from_db()
        self.assertGreater(draft.loan_carryover, 0)
        self.assertEqual(draft.loan_carryover, Decimal("200000.00") - draft.loan_deduction)
        post_eos_settlement(draft.pk, actor=self.user)
        draft.refresh_from_db()
        self.assertEqual(draft.status, EndOfServiceSettlement.Status.POSTED)
