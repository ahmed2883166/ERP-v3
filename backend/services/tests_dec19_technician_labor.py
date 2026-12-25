"""MH-011: توزيع تكلفة عمالة الفنيين على أوامر الشغل والعقود بالساعات.

تحليل ربحية فقط — لا قيد ولا ترحيل. الأرقام المقصودة:
تكلفة 1,000 على 100 ساعة حضور ⇒ 10/ساعة؛ أمر 30 ساعة = 300 وأمر 20 = 200،
والباقي 500 «غير موزّع» (وقت غير مفوتَر) ظاهر لا مخفي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.models import AttendanceRecord, Employee, PayrollCycle, PayrollResult
from partners.models import Customer
from retail.tests import make_company

from .models import ServiceContract, ServiceOrder
from .tests import ServicesBase
from .services import technician_labor_allocation

JAN = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class TechnicianLaborAllocationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=JAN[0],
            period_end=JAN[1],
            payment_date=datetime.date(2027, 2, 5),
        )
        self.technician = Employee.objects.create(
            company=self.company,
            code="T-001",
            full_name_ar="فني أول",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("8000"),
            currency=self.company.currency,
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل خدمات")
        self.contract = ServiceContract.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            title="عقد صيانة",
            start_date=JAN[0],
        )

    def _post_cycle(self):
        """حارس التوزيع: من دورة **مرحّلة** فقط، ونتائج المرتبات لا تُنشأ
        بعد الترحيل. التست كان يبني مسودة ويوزّع منها؛ صار يبني النتائج في
        المسودة ثم يُرحّل الدورة قبل التوزيع."""
        PayrollCycle.objects.filter(pk=self.cycle.pk).update(status=PayrollCycle.Status.POSTED)
        self.cycle.refresh_from_db()

    def _payroll_result(self, employee, cost="1000"):
        return PayrollResult.objects.create(
            cycle=self.cycle,
            employee=employee,
            basic_salary_snapshot=Decimal("8000"),
            earnings_total=Decimal("800"),
            employee_deductions_total=Decimal("0"),
            employer_share_total=Decimal("200"),
            net_pay=Decimal("800"),
            company_cost=Decimal(cost),
        )

    def _attendance(self, employee, hours, overtime="0"):
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=datetime.date(2027, 1, 15),
            status=AttendanceRecord.Status.PRESENT,
            worked_hours=Decimal(str(hours)),
            overtime_hours=Decimal(str(overtime)),
        )

    def _order(self, hours, *, title="أمر", contract=None, technician=None):
        return ServiceOrder.objects.create(
            company=self.company,
            branch=self.branch,
            contract=self.contract if contract is None else contract,
            customer=self.customer,
            technician=technician or self.technician,
            title=title,
            status=ServiceOrder.Status.DONE,
            order_date=datetime.date(2027, 1, 20),
            actual_hours=Decimal(str(hours)),
        )

    def test_allocates_by_hours_and_reports_unallocated(self):
        self._payroll_result(self.technician)
        self._attendance(self.technician, "90", "10")  # 100 ساعة
        first = self._order("30", title="أمر أ")
        second = self._order("20", title="أمر ب")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        self.assertEqual(result["basis"]["total_cost"], "1000.00")
        self.assertEqual(result["basis"]["total_hours"], "100.00")
        self.assertEqual(result["basis"]["weighted_rate"], "10.000000")
        by_order = {row["order_id"]: row for row in result["orders"]}
        self.assertEqual(by_order[first.pk]["allocated_cost"], "300.00")
        self.assertEqual(by_order[second.pk]["allocated_cost"], "200.00")
        technician = result["technicians"][0]
        self.assertEqual(technician["allocated_cost"], "500.00")
        self.assertEqual(technician["unallocated_cost"], "500.00")
        self.assertEqual(result["totals"]["unallocated"], "500.00")
        self.assertEqual(result["contracts"][0]["allocated_cost"], "500.00")
        self.assertEqual(result["contracts"][0]["hours"], "50.00")

    def test_order_without_hours_takes_no_cost_and_is_counted(self):
        self._payroll_result(self.technician)
        self._attendance(self.technician, "100")
        with_hours = self._order("40", title="بساعات")
        without = self._order("0", title="بلا ساعات")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        by_order = {row["order_id"]: row for row in result["orders"]}
        self.assertNotIn(without.pk, by_order)
        self.assertEqual(by_order[with_hours.pk]["allocated_cost"], "400.00")
        self.assertEqual(result["totals"]["orders_without_hours"], 1)
        self.assertEqual(result["technicians"][0]["orders_without_hours"], 1)
        self.assertEqual(result["totals"]["unallocated"], "600.00")

    def test_technician_without_attendance_gets_no_rate(self):
        self._payroll_result(self.technician)
        self._order("10")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        technician = result["technicians"][0]
        self.assertIsNone(technician["rate_per_hour"])
        self.assertEqual(technician["allocated_cost"], "0.00")
        self.assertEqual(technician["unallocated_cost"], "1000.00")
        self.assertIn("لا ساعات حضور", technician["reason"])
        self.assertEqual(result["totals"]["allocated"], "0.00")

    def test_order_hours_above_attendance_shows_negative_unallocated(self):
        self._payroll_result(self.technician)
        self._attendance(self.technician, "10")
        self._order("20")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        self.assertEqual(result["totals"]["allocated"], "2000.00")
        self.assertEqual(result["totals"]["unallocated"], "-1000.00")
        self.assertIn("أكبر من ساعات الحضور", result["note_ar"])

    def test_fingerprint_changes_when_cycle_inputs_change(self):
        result = self._payroll_result(self.technician)
        self._attendance(self.technician, "100")
        self._order("30")
        self._post_cycle()
        before = technician_labor_allocation(self.cycle)["fingerprint"]

        # تعديل مباشر بلا save: النموذج يرفض تعديل نتيجة بعد ترحيل الدورة.
        # التست يحاكي لقطة قديمة (دورة تغيّرت بعد حفظ التوزيع) لا تعديلًا
        # مشروعًا في دورة مرحّلة.
        PayrollResult.objects.filter(pk=result.pk).update(company_cost=Decimal("2000"))
        after = technician_labor_allocation(self.cycle)["fingerprint"]

        self.assertNotEqual(before, after)
        self.assertEqual(technician_labor_allocation(self.cycle)["basis"]["weighted_rate"], "20.000000")

    def test_fingerprint_changes_when_order_hours_change(self):
        """ساعات الأمر أساس التوزيع: تعديلها بعد حفظ توزيع يجعل المحفوظ قديمًا."""
        self._payroll_result(self.technician)
        self._attendance(self.technician, "100")
        order = self._order("30")
        self._post_cycle()
        before = technician_labor_allocation(self.cycle)["fingerprint"]

        order.actual_hours = Decimal("50")
        order.save(update_fields=["actual_hours"])
        after = technician_labor_allocation(self.cycle)["fingerprint"]

        self.assertNotEqual(before, after)
        self.assertEqual(technician_labor_allocation(self.cycle)["orders"][0]["allocated_cost"], "500.00")

    def test_branch_scope_excludes_other_branch_orders(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        self._payroll_result(self.technician)
        self._attendance(self.technician, "100")
        mine = self._order("10", title="فرعي")
        ServiceOrder.objects.create(
            company=self.company,
            branch=other_branch,
            contract=self.contract,
            customer=self.customer,
            technician=self.technician,
            title="فرع آخر",
            status=ServiceOrder.Status.DONE,
            order_date=datetime.date(2027, 1, 20),
            actual_hours=Decimal("10"),
        )

        self._post_cycle()
        result = technician_labor_allocation(self.cycle, branch=self.branch)

        self.assertEqual([row["order_id"] for row in result["orders"]], [mine.pk])
        self.assertEqual(result["totals"]["allocated"], "100.00")
        self.assertIn("على مستوى الشركة", result["note_ar"])

    def test_technician_with_hours_but_no_orders_has_reason(self):
        self._payroll_result(self.technician)
        self._attendance(self.technician, "100")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        technician = result["technicians"][0]
        self.assertEqual(technician["rate_per_hour"], "10.000000")
        self.assertEqual(technician["unallocated_cost"], "1000.00")
        self.assertIn("بلا أوامر شغل", technician["reason"])

    def test_company_wide_note_does_not_claim_branch_scope(self):
        self._payroll_result(self.technician)
        self._attendance(self.technician, "100")
        self._order("10")

        self._post_cycle()
        result = technician_labor_allocation(self.cycle)

        self.assertNotIn("على مستوى الشركة", result["note_ar"])


class TechnicianLaborEndpointTests(ServicesBase):
    """الـendpoint: متاح بصلاحية عرض التقارير ومحصور بالشركة والفرع."""

    def setUp(self):
        super().setUp()
        self.cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=JAN[0],
            period_end=JAN[1],
            payment_date=datetime.date(2027, 2, 5),
            # نفس الحارس: التقرير من دورة مرحّلة.
            status=PayrollCycle.Status.POSTED,
        )

    def test_endpoint_returns_allocation_payload(self):
        resp = self.client.get("/api/services/technician-labor/", {"cycle": self.cycle.pk})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("technicians", resp.data)
        self.assertIn("weighted_rate", resp.data["basis"])
        self.assertEqual(resp.data["cycle"]["id"], self.cycle.pk)

    def test_endpoint_requires_cycle(self):
        resp = self.client.get("/api/services/technician-labor/")

        self.assertEqual(resp.status_code, 400)

    def test_endpoint_refuses_cycle_of_another_company(self):
        from core.services import create_company_with_setup
        from core.testing import unique_company_name

        other_company = create_company_with_setup(name=unique_company_name())
        foreign = PayrollCycle.objects.create(
            company=other_company,
            period_start=JAN[0],
            period_end=JAN[1],
            payment_date=datetime.date(2027, 2, 5),
        )

        resp = self.client.get("/api/services/technician-labor/", {"cycle": foreign.pk})

        self.assertEqual(resp.status_code, 404)

    def test_endpoint_refused_without_services_view(self):
        """مستخدم بلا services:view لا يصل للتقرير أصلًا."""
        self.client.force_authenticate(user=self.viewer)

        resp = self.client.get("/api/services/technician-labor/", {"cycle": self.cycle.pk})

        self.assertEqual(resp.status_code, 403)

    def test_endpoint_refused_for_branch_limited_user(self):
        """عرض التقارير وحده لا يكفي: الأداة تحتاج «كل الفروع»."""
        self.client.force_authenticate(user=self.accountant)

        resp = self.client.get("/api/services/technician-labor/", {"cycle": self.cycle.pk})

        self.assertEqual(resp.status_code, 403)
        self.assertIn("كل الفروع", str(resp.data))

    def test_branch_limited_user_gets_403_before_existence_check(self):
        """مستخدم مقيّد بفرع لا يفرّق بين دورة موجودة وغير موجودة: الاتنين 403."""
        self.client.force_authenticate(user=self.accountant)

        existing = self.client.get("/api/services/technician-labor/", {"cycle": self.cycle.pk})
        missing = self.client.get("/api/services/technician-labor/", {"cycle": 999999})

        self.assertEqual(existing.status_code, 403)
        self.assertEqual(missing.status_code, 403)
