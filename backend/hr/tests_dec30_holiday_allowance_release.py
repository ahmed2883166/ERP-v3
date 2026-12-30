"""٣٠ ديسمبر — بدل الإجازات: من اعتماد الدورة إلى القيد وصافي المستحق.

سيناريو كامل على شركة وموظف يُنشآن داخل التست: عطلة مدفوعة + حضور مسجّل،
دورة بدل عطلات تُعتمد فتُولّد سطر الموظف (أجر اليوم × ٢ × أيام الحضور)،
ثم دورة مرتبات تحتوي فترة الدورة تسحب السطر مرة واحدة، والترحيل يقيده
على حسابي النوع المربوطين (لا على 6200/2200 المجمّعين) ويضيفه لصافي
المستحق على 2200.

كما يغطي «فك القفل» كما هو في الكود فعلًا: `release_holiday_allowance_run`
معناها فك حجز السطور من دورة مرتبات لم تُعتمد بعد — لا صرفًا نقديًا. فك
القفل مسموح والدورة مسودة/محسوبة، ومرفوض بعد اعتماد/ترحيل الدورة.

تغطية قائمة بالفعل (لا تُعاد هنا): احتساب المستحق نفسه (أجر اليوم × ٢ ×
أيام العطلات المدفوعة التي حضرها) في
hr/tests_dec28_limits_reports.py::HolidayAllowanceTests.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry, JournalLine
from hr.models import (
    AttendanceRecord,
    HolidayAllowanceLine,
    HolidayAllowanceRun,
    PayrollComponent,
    PayrollResultLine,
    PublicHoliday,
)
from hr.services import money
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))
HOLIDAY_CODE = "HOL30"


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class HolidayAllowancePaymentTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="H700", basic="10000", insured=False, insurance_wage="0", hire="2026-01-01")
        self.holiday = PublicHoliday.objects.create(
            company=self.company,
            date=datetime.date(2027, 1, 7),
            name_ar="عيد الميلاد",
            is_paid=True,
        )
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=self.holiday.date,
            status=AttendanceRecord.Status.PRESENT,
        )
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code=HOLIDAY_CODE,
            name_ar="بدل عطلات",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )
        # حسابا النوع المربوطان: مصروف بدل عطلات ومستحقه — مختلفان عن
        # 6200/2200 عمدًا، وإلا ما بان أثر الربط. 6215 حساب مبذور أصلًا في
        # دليل الشركة (مصروف مخصص الإجازات)، فالإنشاء الأعمى كان بيصطدم
        # بقيد التفرّد (company, code) ويرمي IntegrityError في setUp.
        self.allowance_expense, _ = ChartOfAccount.objects.get_or_create(
            company=self.company,
            code="6215",
            defaults={"name_ar": "مصروف بدل عطلات", "kind": ChartOfAccount.Kind.EXPENSE},
        )
        self.allowance_payable, _ = ChartOfAccount.objects.get_or_create(
            company=self.company,
            code="2215",
            defaults={"name_ar": "مستحق بدل عطلات", "kind": ChartOfAccount.Kind.LIABILITY},
        )
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.holiday_allowance_expense_account = self.allowance_expense
        settings_row.holiday_allowance_payable_account = self.allowance_payable
        settings_row.save(update_fields=["holiday_allowance_expense_account", "holiday_allowance_payable_account"])
        # أجر اليوم ١٠٬٠٠٠ ÷ ٣٠ = ٣٣٣.٣٣، والبدل = ٣٣٣.٣٣ × ٢ × يوم = ٦٦٦.٦٦.
        self.expected_allowance = money(money(Decimal("10000") / Decimal("30")) * 2)
        self.run = HolidayAllowanceRun.objects.create(
            company=self.company,
            title="بدل عطلات يناير",
            component=self.component,
            period_start=JAN_2027[0],
            period_end=JAN_2027[1],
            created_by=self.user,
        )

    def _approve_run(self):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/holiday-allowance-runs/{self.run.pk}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.run.refresh_from_db()
        return self.run

    def _release_run(self):
        return self.client.post(f"/api/hr/holiday-allowance-runs/{self.run.pk}/release/", {}, format="json")

    def _holiday_lines(self, cycle_id):
        return PayrollResultLine.objects.filter(
            result__cycle_id=cycle_id,
            code_snapshot=HOLIDAY_CODE,
            display_only=False,
        )

    def _posted_gl(self, code):
        rows = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=JournalEntry.Status.POSTED,
            account__code=code,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))

    def test_approved_allowance_posts_on_its_own_accounts_and_raises_net_payable(self):
        self._approve_run()
        self.assertEqual(self.run.status, HolidayAllowanceRun.Status.APPROVED)
        line = self.run.lines.get(employee=self.employee)
        self.assertEqual(line.holiday_days, 1)
        self.assertEqual(money(line.amount), self.expected_allowance)

        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "calculated")
        # السطر دخل الدورة مرة واحدة ومُقفل عليها.
        self.assertEqual(self._holiday_lines(cycle_id).count(), 1)
        line.refresh_from_db()
        self.assertEqual(line.included_cycle_id, cycle_id)
        # الدورة بتحفظ ربطها على رأس التشغيل بعد الاحتساب، و`self.run` في
        # الذاكرة أقدم من الحفظ — بلا refresh الحقل يقرأ None ويوهم بعيب.
        self.run.refresh_from_db()
        self.assertEqual(self.run.payroll_cycle_id, cycle_id)

        cycle = self._run_cycle_to(cycle_id, "posted")
        result = cycle.results.get(employee=self.employee)
        # المستحق دخل الاستحقاقات، والصافي على 2200 يشمله.
        self.assertEqual(money(result.earnings_total), money(Decimal("10000") + self.expected_allowance))
        entry = cycle.journal_entry
        lines = {(row.account.code, money(row.debit), money(row.credit)) for row in entry.lines.all()}
        # القيد على حسابي النوع المربوطين لا على 6200/2200 المجمّعين.
        self.assertIn(("6215", self.expected_allowance, Decimal("0.00")), lines)
        self.assertIn(("2215", Decimal("0.00"), self.expected_allowance), lines)
        self.assertEqual(
            sum(row.debit for row in entry.lines.all()),
            sum(row.credit for row in entry.lines.all()),
        )
        # 2200 يحمل صافي الموظف **ناقص** البدل، لأن البدل نفسه اتقيّد على
        # 2215 (السطرين اللي فوق): مجموع الائتمانين = صافي المستحق.
        payable_credit = sum(money(row.credit) for row in entry.lines.all() if row.account.code == "2200")
        self.assertEqual(payable_credit, money(money(result.net_pay) - self.expected_allowance))
        self.assertEqual(self._posted_gl("2215"), -self.expected_allowance)
        self.assertEqual(self._posted_gl("6215"), self.expected_allowance)

    def test_the_same_allowance_is_not_pulled_into_a_second_cycle(self):
        self._approve_run()
        jan = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(jan, "calculated")
        self.assertEqual(self._holiday_lines(jan).count(), 1)

        feb = self._cycle(period=FEB_2027, payment="2027-03-05")
        self._run_cycle_to(feb, "calculated")
        # بدل يناير لا يُسحب تاني في دورة فبراير: يُصرف مرة واحدة.
        self.assertEqual(self._holiday_lines(feb).count(), 0)
        self.assertEqual(HolidayAllowanceLine.objects.filter(run=self.run, included_cycle=jan).count(), 1)

    def test_release_unlocks_lines_only_while_the_cycle_is_not_committed(self):
        self._approve_run()
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "calculated")
        self.assertEqual(self.run.lines.get().included_cycle_id, cycle_id)

        # الدورة محسوبة (مسودة): فك القفل مسموح.
        released = self._release_run()
        self.assertEqual(released.status_code, 200, released.content)
        self.run.refresh_from_db()
        self.assertIsNone(self.run.lines.get().included_cycle_id)
        self.assertIsNone(self.run.payroll_cycle_id)

        # تُحتسب من جديد فتُحجز، ثم تُعتمد: لا فك قفل بعدها.
        self._run_cycle_to(cycle_id, "approved")
        blocked = self._release_run()
        self.assertEqual(blocked.status_code, 400, blocked.content)
        self.run.refresh_from_db()
        self.assertEqual(self.run.lines.get().included_cycle_id, cycle_id)

    def test_release_is_refused_after_the_cycle_is_posted(self):
        self._approve_run()
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "posted")

        blocked = self._release_run()
        self.assertEqual(blocked.status_code, 400, blocked.content)
        self.run.refresh_from_db()
        self.assertEqual(self.run.lines.get().included_cycle_id, cycle_id)
