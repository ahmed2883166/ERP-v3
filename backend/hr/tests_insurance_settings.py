"""شاشة إعدادات التأمينات: فترات سريان مؤرخة بنسب وحدود قابلة للتعديل.

- الأرقام تُقرأ وتُكتب من نفس مصدر المحرك (PayrollRuleSet.configuration).
- فترتان متداخلتان مرفوضتان برسالة عربية.
- فترة استُخدمت في دورة مرتبات لا تُعدَّل بأثر رجعي.
- الاحتساب يقرأ الفترة الواقعة فيها نهاية فترة الدورة: دورة قديمة تستخدم
  نسبها القديمة، ودورة جديدة تستخدم النسب الجديدة.
"""

from decimal import Decimal

from hr.models import PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

MAR_2027 = ("2027-03-01", "2027-03-31")


class InsuranceSettingsApiTests(HrTestBase):
    def _get(self):
        return self.client.get("/api/hr/insurance-settings/")

    def _post(self, **body):
        return self.client.post("/api/hr/insurance-settings/", body, format="json")

    def test_current_period_is_returned_with_numbers(self):
        resp = self._get()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["country"], "EG")
        period = next(p for p in resp.data["periods"] if p["id"] == self.ruleset.pk)
        self.assertEqual(period["insurance"]["min_base"], "2700.00")
        self.assertEqual(period["insurance"]["max_base"], "16700.00")
        self.assertEqual(period["insurance"]["employee_rate"], "11.00")
        self.assertEqual(period["insurance"]["employer_rate"], "18.75")
        self.assertFalse(period["locked"])
        self.assertEqual(
            sorted(component["code"] for component in period["components"]),
            ["INS-EMP", "INS-EMPR"],
        )

    def test_overlapping_period_is_refused_in_arabic(self):
        resp = self._post(
            effective_from="2027-01-01",
            effective_to="2027-12-31",
            min_base="3000",
            max_base="18000",
            employee_rate="11",
            employer_rate="19",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتداخل", str(resp.data))

    def test_new_period_after_closing_the_old_one(self):
        resp = self.client.patch(
            f"/api/hr/insurance-settings/{self.ruleset.pk}/",
            {"effective_to": "2027-02-28"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._post(
            effective_from="2027-03-01",
            min_base="3000",
            max_base="18000",
            employee_rate="11",
            employer_rate="19",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data["effective_to"])
        self.assertEqual(resp.data["insurance"]["max_base"], "18000.00")
        self.assertEqual(len(self._get().data["periods"]), 2)

    def test_period_used_by_a_cycle_is_not_editable(self):
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        resp = self.client.patch(
            f"/api/hr/insurance-settings/{self.ruleset.pk}/",
            {"employee_rate": "12"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("دورة مرتبات", str(resp.data))

    def test_rates_cannot_be_negative_or_above_hundred(self):
        self.client.patch(
            f"/api/hr/insurance-settings/{self.ruleset.pk}/",
            {"effective_to": "2027-02-28"},
            format="json",
        )
        resp = self._post(
            effective_from="2027-03-01",
            min_base="3000",
            max_base="18000",
            employee_rate="120",
            employer_rate="19",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._post(
            effective_from="2027-03-01",
            min_base="20000",
            max_base="18000",
            employee_rate="11",
            employer_rate="19",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الحد الأقصى", str(resp.data))

    def test_calculation_uses_the_period_effective_at_the_cycle_date(self):
        """دورة يناير بنسبة 11%، ودورة مارس بنسبة 12% بعد فترة جديدة."""
        employee = self._employee(code="E801", basic="30000", insured=True, insurance_wage="30000")
        january = self._cycle()
        self.client.patch(
            f"/api/hr/insurance-settings/{self.ruleset.pk}/",
            {"effective_to": "2027-02-28"},
            format="json",
        )
        resp = self._post(
            effective_from="2027-03-01",
            min_base="2700",
            max_base="16700",
            employee_rate="12",
            employer_rate="18.75",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        march_ruleset = resp.data["id"]
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": MAR_2027[0],
                "period_end": MAR_2027[1],
                "payment_date": "2027-04-05",
                "rule_set": march_ruleset,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        march = resp.data["id"]

        calculate_payroll_cycle(january, actor=self.user)
        calculate_payroll_cycle(march, actor=self.user)

        jan_result = PayrollResult.objects.get(cycle_id=january, employee=employee)
        mar_result = PayrollResult.objects.get(cycle_id=march, employee=employee)
        jan_ins = {line.code_snapshot: line.amount for line in jan_result.lines.all()}["INS-EMP"]
        mar_ins = {line.code_snapshot: line.amount for line in mar_result.lines.all()}["INS-EMP"]
        # 16,700 × 11% ثم 16,700 × 12% (الوعاء مقصوص على الحد الأقصى).
        self.assertEqual(jan_ins, Decimal("1837.00"))
        self.assertEqual(mar_ins, Decimal("2004.00"))
        self.assertEqual(PayrollCycle.objects.get(pk=march).rule_set_id, march_ruleset)

    def test_preview_uses_insurance_wage_and_clamps_it(self):
        """المعاينة تحسب من الأجر التأميني بعد الحد الأدنى والأقصى، بنفس المحرك."""
        employee = self._employee(code="E802", basic="30000", insured=True, insurance_wage="30000")
        resp = self.client.get(f"/api/hr/insurance-settings/?employee={employee.pk}&on=2027-01-15")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["insurance_wage"], "30000.00")
        self.assertEqual(resp.data["base"], "16700.00")
        self.assertEqual(resp.data["employee_share"], "1837.00")
        self.assertEqual(resp.data["employer_share"], "3131.25")

    def test_preview_refuses_a_date_without_an_effective_period(self):
        employee = self._employee(code="E803", basic="10000", insured=True, insurance_wage="10000")
        resp = self.client.get(f"/api/hr/insurance-settings/?employee={employee.pk}&on=2020-01-15")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فترة تأمينات", str(resp.data))
