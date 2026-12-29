"""قيود دورة المكافآت: لا قيد لدورة المكافآت نفسها — المكافأة تُقيَّد مع المرتبات.

أحمد (٢٧ ديسمبر ٢٠٢٦): «والمكافآت القيود اليومية عند الاعتماد تظهر» — أي
لينك قيود اليومية زي دورة المرتبات. والكود يقول إن **دورة المكافآت لا
تُرحّل قيدًا بنفسها**: المعتمدة تُسحب في أول احتساب مرتبات، ومبلغها يصبح
بند استحقاق في دورة المرتبات، والقيد يُرحَّل مع تلك الدورة
(`source_type="payroll"`, `source_id=<دورة المرتبات>`) لا مع دورة المكافآت.

فهذه التستات تثبت ثلاثة أشياء تخدم اللينك مباشرة:
١) الاعتماد لا ينشئ أي قيد — فلا رابط يُفتح على قيود غير موجودة.
٢) قبل الترحيل الحالة `calculated`/`approved` — الشاشة لا تعرض اللينك.
٣) بعد الترحيل الحالة `posted` والقيد موجود بمصدر «payroll» ومعرّف دورة
   المرتبات — وهو بالحرف ما يفتحه اللينك.
"""

from rest_framework.test import APIClient

from accounting.models import JournalEntry
from hr.models import BonusRun, PayrollComponent, PayrollCycle
from hr.tests import HrTestBase


class BonusRunJournalsTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-JRN",
            name_ar="مكافأة اختبار القيود",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )

    def _approved_run(self, employee, amount="5000"):
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": "مكافأة قيود اليومية",
                "component": self.component.pk,
                "scope": "list",
                "employees": [employee.pk],
                "calculation": "fixed",
                "value": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        resp = self.approver_client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return run_id

    def _run_payload(self, run_id):
        resp = self.client.get(f"/api/hr/bonus-runs/{run_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_approval_creates_no_journal_and_link_follows_the_payroll_cycle(self):
        employee = self._employee(code="E001", basic="30000")
        run_id = self._approved_run(employee)

        # ١) الاعتماد نفسه لا يقيّد شيئًا: لا قيد لدورة المكافآت ولا غيره.
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(source_type__in=("bonus_run", "employee_bonus")).count(), 0)
        payload = self._run_payload(run_id)
        self.assertEqual(payload["status"], "approved")
        self.assertIsNone(payload["payroll_cycle"])
        self.assertIsNone(payload["payroll_cycle_status"])
        self.assertIsNone(payload["payroll_cycle_period"])

        # ٢) الاحتساب يسحب المكافأة: الدورة مسندة، لكن لا قيد قبل الترحيل.
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        run = BonusRun.objects.get(pk=run_id)
        self.assertEqual(run.payroll_cycle_id, cycle_id)
        payload = self._run_payload(run_id)
        self.assertEqual(payload["payroll_cycle"], cycle_id)
        self.assertEqual(payload["payroll_cycle_status"], "calculated")
        self.assertIn("—", payload["payroll_cycle_period"] or "")
        # التنبيه قبل الترحيل يحمل اسم الدورة ورقمها، فيجدها المستخدم في شاشة
        # المرتبات من غير بحث.
        self.assertEqual(payload["payroll_cycle_label"], f"{cycle.period_start:%Y-%m} — دورة {cycle_id}")
        self.assertEqual(JournalEntry.objects.filter(source_type="payroll").count(), 0)

        # ٣) بعد الترحيل: القيد موجود بمصدر «payroll» ومعرّف دورة المرتبات،
        #    والحالة posted — وهي شرط ظهور اللينك في الشاشة.
        self._run_cycle_to(cycle_id, "posted")
        payload = self._run_payload(run_id)
        self.assertEqual(payload["payroll_cycle_status"], "posted")
        entries = JournalEntry.objects.filter(source_type="payroll", source_id=str(cycle_id))
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(debit, credit)
        # المكافأة دخلت القيد فعلًا: بند الاستحقاق موجود في نتيجة الدورة.
        self.assertEqual(BonusRun.objects.get(pk=run_id).status, BonusRun.Status.INCLUDED)

    def test_posted_cycle_of_another_run_is_not_mistaken_for_this_one(self):
        """اللينك يحمل معرّف الدورة نفسها: دورة أخرى مرحّلة لا تُظهر قيودها."""
        first = self._employee(code="E001", basic="30000")
        run_id = self._approved_run(first)
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        payload = self._run_payload(run_id)
        self.assertEqual(payload["payroll_cycle"], cycle_id)
        # دورة ثانية مرحّلة لها قيدها المستقل، ولا تخصّ دورة المكافأة هذه.
        second_cycle = self._cycle(period=("2027-02-01", "2027-02-28"), payment="2027-03-05")
        self._run_cycle_to(second_cycle, "posted")
        payload = self._run_payload(run_id)
        self.assertEqual(payload["payroll_cycle"], cycle_id)
        self.assertNotEqual(payload["payroll_cycle"], second_cycle)
        self.assertEqual(
            JournalEntry.objects.filter(source_type="payroll", source_id=str(second_cycle)).count(),
            1,
        )
        self.assertEqual(
            JournalEntry.objects.filter(source_type="payroll", source_id=str(cycle_id)).count(),
            1,
        )
        # ومجموع قيود المصدر لا يختلط: لكل دورة قيدها.
        self.assertEqual(JournalEntry.objects.filter(source_type="payroll").count(), 2)
