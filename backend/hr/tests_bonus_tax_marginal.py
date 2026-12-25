"""ضريبة المكافأة: فرق سنوي في شهر الصرف، ولا مساس بوعاء التأمين.

قرار أحمد (16/12/2026):
- المكافأة لا تدخل أجر الاشتراك مطلقًا؛ وعاء التأمين = الأجر التأميني +
  البنود المعلّم عليها فقط.
- المكافأة لا تُضاف للوعاء الشهري ثم تُضرب × 12 (كانت تُضخَّم كأنها تُصرف
  كل شهر)؛ تُحسب ضريبتها فرقًا سنويًا مرة واحدة في شهر الصرف.
- الفرق يُحسب تراكميًا: الوعاء السنوي + مكافآت سابقة صُرفت له في دورات
  مرحّلة من نفس السنة المالية.
"""

from decimal import Decimal

from hr.models import PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

FEB_2027 = ("2027-02-01", "2027-02-28")


class BonusTaxTests(HrTestBase):
    def _bonus_component(self, code="BONUS-T", taxable=True, insurance_flag=False):
        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar="مكافأة أداء",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
            affects_taxable_base=taxable,
            affects_insurance_base=insurance_flag,
            # الإعفاء من ضريبة المرتبات يحتاج سندًا مكتوبًا (م ٩ ق ٩١/٢٠٠٥،
            # وم ١٣ هي الاستثناء) — التست بيقيس أثر الإعفاء على الضريبة،
            # والسند شرط لحفظ البند أصلًا.
            tax_exemption_reference="" if taxable else "م ١٣ — مكافأة استثنائية بسند مجلس إدارة",
        )

    def _bonus_run(self, component, employee, amount, title="دورة مكافآت"):
        """دورة مكافآت معتمدة بسطر واحد — تُسحب في أول احتساب يشمل الموظف."""
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": title,
                "component": component.pk,
                "scope": "list",
                "employees": [employee.pk],
                "calculation": "fixed",
                "value": str(amount),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return run_id

    def _amounts(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def test_bonus_does_not_change_insurance_contribution(self):
        employee = self._employee(code="E701", basic="30000", insured=True, insurance_wage="30000")
        plain_cycle = self._cycle()
        calculate_payroll_cycle(plain_cycle, actor=self.user)
        plain = self._amounts(plain_cycle, employee)

        component = self._bonus_component()
        self._bonus_run(component, employee, "5000")
        bonus_cycle = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(bonus_cycle, actor=self.user)
        with_bonus = self._amounts(bonus_cycle, employee)

        self.assertEqual(plain["INS-EMP"], with_bonus["INS-EMP"], with_bonus)
        self.assertEqual(plain["INS-EMPR"], with_bonus["INS-EMPR"], with_bonus)

    def test_insurance_flag_on_bonus_component_is_ignored(self):
        employee = self._employee(code="E702", basic="30000", insured=True, insurance_wage="30000")
        plain_cycle = self._cycle()
        calculate_payroll_cycle(plain_cycle, actor=self.user)
        plain = self._amounts(plain_cycle, employee)

        component = self._bonus_component(code="BONUS-INS", insurance_flag=True)
        self._bonus_run(component, employee, "5000")
        bonus_cycle = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(bonus_cycle, actor=self.user)
        with_bonus = self._amounts(bonus_cycle, employee)

        self.assertEqual(plain["INS-EMP"], with_bonus["INS-EMP"], with_bonus)

    def test_bonus_tax_is_annual_difference_not_annualized(self):
        """أساسي 30,000 مؤمَّن على 30,000: الوعاء الشهري بعد التأمينات 28,163.

        السنوي = 337,956 − 20,000 = 317,950، وضريبة الشهر العادية 4,690.73. مكافأة 10,000 في شريحة
        22.5% → ضريبتها 2,250.00 مرة واحدة، لا 2,250 × 12.
        """
        employee = self._employee(code="E703", basic="30000", insured=True, insurance_wage="30000")
        component = self._bonus_component()
        self._bonus_run(component, employee, "10000")
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        amounts = self._amounts(cycle_id, employee)
        self.assertEqual(amounts["BASIC"], Decimal("30000.00"), amounts)
        self.assertEqual(amounts["INS-EMP"], Decimal("1837.00"), amounts)
        self.assertEqual(amounts["TAX"], Decimal("4690.73"), amounts)
        self.assertEqual(amounts["BONUS-T"], Decimal("10000.00"), amounts)
        self.assertEqual(amounts["TAX-BONUS"], Decimal("2250.00"), amounts)

    def test_untaxable_bonus_adds_no_tax(self):
        employee = self._employee(code="E704", basic="30000", insured=True, insurance_wage="30000")
        component = self._bonus_component(code="BONUS-NT", taxable=False)
        self._bonus_run(component, employee, "10000")
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        amounts = self._amounts(cycle_id, employee)
        self.assertNotIn("TAX-BONUS", amounts, amounts)
        self.assertEqual(amounts["TAX"], Decimal("4690.73"), amounts)
        self.assertEqual(amounts["BONUS-NT"], Decimal("10000.00"), amounts)

    def test_second_bonus_in_same_year_is_taxed_cumulatively(self):
        """مكافأة ثانية في نفس السنة تُضري على الوعاء + المكافأة الأولى.

        أساسي 12,000 مؤمَّن على 12,000: الوعاء الشهري 10,680، السنوي 108,160.
        مكافأة 200,000 في يناير (دورة مرحّلة) ثم 200,000 في فبراير:
        - الفرق الأول 42,704.00 (من 108,160 إلى 308,160).
        - الفرق الثاني 47,704.00 (من 308,160 إلى 508,160) — لو حُسب كل فرق
          على الوعاء العادي وحده لكان 42,704.00 أيضًا، وهو خطأ.
        """
        employee = self._employee(code="E705", basic="12000", insured=True, insurance_wage="12000")
        component = self._bonus_component(code="BONUS-CUM")

        self._bonus_run(component, employee, "200000", title="مكافأة يناير")
        january = self._cycle()
        self._run_cycle_to(january, "posted")
        jan_amounts = self._amounts(january, employee)
        self.assertEqual(jan_amounts["TAX-BONUS"], Decimal("42704.00"), jan_amounts)

        self._bonus_run(component, employee, "200000", title="مكافأة فبراير")
        february = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(february, actor=self.user)
        feb_amounts = self._amounts(february, employee)
        self.assertEqual(feb_amounts["TAX-BONUS"], Decimal("47704.00"), feb_amounts)

    def test_recalculation_does_not_double_count_the_same_bonus(self):
        employee = self._employee(code="E706", basic="30000", insured=True, insurance_wage="30000")
        component = self._bonus_component(code="BONUS-RE")
        self._bonus_run(component, employee, "10000")
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        calculate_payroll_cycle(cycle_id, actor=self.user)
        amounts = self._amounts(cycle_id, employee)
        self.assertEqual(amounts["TAX-BONUS"], Decimal("2250.00"), amounts)
        self.assertEqual(amounts["BONUS-RE"], Decimal("10000.00"), amounts)
