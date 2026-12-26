"""بنود HR المتوسطة المفتوحة (تقرير المراجعة العميقة ٢٦/١٢).

١) عكس صرف/ترحيل دورة قديمة وهي محاطة بدورات أحدث: كان يُقبل ثم تُرفض
   إعادة ترحيلها (حارس الترتيب في الترحيل وحده)، فمرتبات الشهر تخرج من
   الدفتر بلا طريق للعودة. الإصلاح: نفس حارس الترتيب على العكسين.

٢) فترة دورة المكافأة المستهدفة (target_period_start/end) موجودة في
   النموذج والمحرك وراجعها قرار M-052، لكن الـSerializer لم يعرضها فكان
   إنشاؤها من الـAPI يُرفض 400 «حقل غير معروف». الإصلاح: عرض الحقلين
   برفض 400 لطرف واحد أو فترة مقلوبة (بدل IntegrityError).
"""

import datetime
from decimal import Decimal

from hr.models import BonusRun, PayrollComponent, PayrollCycle
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


class ReverseOrderGuardTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="RO1", basic="10000", insured=False, insurance_wage="0")

    def _two_posted_cycles(self):
        jan = self._cycle(period=JAN_2027, payment="2027-02-05")
        feb = self._cycle(period=FEB_2027, payment="2027-03-05")
        self._run_cycle_to(jan, "posted")
        self._run_cycle_to(feb, "posted")
        return jan, feb

    def _reverse_posting(self, cycle_id):
        return self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/reverse_posting/", {}, format="json")

    def _reverse_payment(self, cycle_id):
        return self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/reverse_payment/", {}, format="json")

    def _pay(self, cycle_id):
        return self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )

    def test_reversing_older_posting_is_refused_while_a_newer_cycle_is_posted(self):
        jan, feb = self._two_posted_cycles()
        resp = self._reverse_posting(jan)
        self.assertEqual(resp.status_code, 400, resp.content)
        # يناير باقية مرحّلة كما هي، وفبراير لم تُمس.
        self.assertEqual(PayrollCycle.objects.get(pk=jan).status, PayrollCycle.Status.POSTED)
        self.assertEqual(PayrollCycle.objects.get(pk=feb).status, PayrollCycle.Status.POSTED)

    def test_reversing_older_payment_is_refused_while_a_newer_cycle_is_paid(self):
        jan, feb = self._two_posted_cycles()
        self._fund("100000")
        for cycle_id in (jan, feb):
            resp = self._pay(cycle_id)
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._reverse_payment(jan)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PayrollCycle.objects.get(pk=jan).status, PayrollCycle.Status.PAID)

    def test_newest_cycle_can_be_reversed_then_the_older_one(self):
        jan, feb = self._two_posted_cycles()
        self._fund("100000")
        for cycle_id in (jan, feb):
            resp = self._pay(cycle_id)
            self.assertEqual(resp.status_code, 200, resp.content)
        # الترتيب الصحيح: عكس صرف الأحدث ثم ترحيله، ثم الأقدم.
        for action, cycle_id in (
            (self._reverse_payment, feb),
            (self._reverse_posting, feb),
            (self._reverse_payment, jan),
            (self._reverse_posting, jan),
        ):
            resp = action(cycle_id)
            self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(PayrollCycle.objects.get(pk=jan).status, PayrollCycle.Status.APPROVED)


class BonusTargetPeriodApiTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="BT1", basic="10000", insured=False, insurance_wage="0")
        # عنصر المكافأة مبذور افتراضيًا في إعداد الشركة.
        self.component, _ = PayrollComponent.objects.get_or_create(
            company=self.company,
            code="BONUS-PERF",
            defaults={
                "name_ar": "مكافأة أداء",
                "kind": PayrollComponent.Kind.EARNING,
                "method": PayrollComponent.Method.FIXED,
                "affects_taxable_base": True,
                "affects_insurance_base": False,
            },
        )

    def _create(self, **extra):
        body = {
            "title": "مكافأة يناير",
            "component": self.component.pk,
            "scope": "list",
            "employees": [self.employee.pk],
            "calculation": "fixed",
            "value": "1000",
        }
        body.update(extra)
        return self.client.post("/api/hr/bonus-runs/", body, format="json")

    def test_create_with_target_period_keeps_both_dates(self):
        resp = self._create(target_period_start="2027-01-01", target_period_end="2027-01-31")
        self.assertEqual(resp.status_code, 201, resp.content)
        run = BonusRun.objects.get(pk=resp.data["id"])
        self.assertEqual(run.target_period_start, datetime.date(2027, 1, 1))
        self.assertEqual(run.target_period_end, datetime.date(2027, 1, 31))

    def test_single_sided_target_period_is_rejected_400(self):
        resp = self._create(target_period_start="2027-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(BonusRun.objects.filter(title="مكافأة يناير").exists())

    def test_inverted_target_period_is_rejected_400(self):
        resp = self._create(target_period_start="2027-01-31", target_period_end="2027-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(BonusRun.objects.filter(title="مكافأة يناير").exists())
