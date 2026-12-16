"""شاشة ضريبة المرتبات: شرائح وإعفاء مؤرخة، وإصدار الشركة يتقدّم على العام.

- الإصدارات العامة (المبذورة) مرجع، وإصدار الشركة يُنشأ من الشاشة ويقرأه
  المحرك أولًا.
- الشرائح تُتحقق: تصاعدية، آخر شريحة مفتوحة، النسب 0–100.
- إصدار مستخدم في احتساب مرتبات لا تُعدَّل شرائحه بأثر رجعي.
"""

from decimal import Decimal

from hr.models import PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

BRACKETS_10 = [{"income_max": None, "brackets": [{"up_to": None, "rate": "10"}]}]


class TaxSettingsApiTests(HrTestBase):
    def _get(self):
        return self.client.get("/api/hr/tax-settings/")

    def _post(self, **body):
        return self.client.post("/api/hr/tax-settings/", body, format="json")

    def test_global_versions_are_listed_with_current_one(self):
        resp = self._get()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["versions"], resp.data)
        global_versions = [v for v in resp.data["versions"] if v["scope"] == "global"]
        self.assertTrue(global_versions)
        current = global_versions[0]
        self.assertEqual(current["annual_personal_exemption"], "20000.0000")
        self.assertTrue(current["bracket_groups"])
        self.assertEqual(resp.data["current_id"], current["id"])
        self.assertEqual([c["code"] for c in resp.data["components"]], ["TAX"])

    def test_company_version_is_created_and_preferred_by_the_engine(self):
        resp = self._post(
            valid_from="2026-01-01",
            annual_personal_exemption="0",
            bracket_groups=BRACKETS_10,
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["scope"], "company")
        self.assertEqual(self._get().data["current_id"], resp.data["id"])

        employee = self._employee(code="E901", basic="30000", insured=True, insurance_wage="30000")
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        amounts = {
            line.code_snapshot: line.amount
            for line in PayrollResult.objects.get(cycle_id=cycle_id, employee=employee).lines.all()
        }
        # إصدار الشركة: 10% على الوعاء السنوي كله ÷ 12 = 337,950 × 10% ÷ 12 = 2,816.25
        # (الجدول العام كان يعطي 4,690.73 لوجود شرائح أدنى بنسب أقل).
        self.assertEqual(amounts["TAX"], Decimal("2816.25"), amounts)

    def test_overlapping_company_version_is_refused(self):
        first = self._post(valid_from="2027-01-01", annual_personal_exemption="0", bracket_groups=BRACKETS_10)
        self.assertEqual(first.status_code, 201, first.content)
        second = self._post(
            valid_from="2027-06-01",
            annual_personal_exemption="0",
            bracket_groups=BRACKETS_10,
        )
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("يتداخل", str(second.data))

    def test_brackets_must_end_with_an_open_bracket(self):
        resp = self._post(
            valid_from="2027-01-01",
            annual_personal_exemption="0",
            bracket_groups=[{"income_max": None, "brackets": [{"up_to": "40000", "rate": "0"}]}],
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مفتوحة", str(resp.data))

    def test_rate_above_hundred_is_refused(self):
        resp = self._post(
            valid_from="2027-01-01",
            annual_personal_exemption="0",
            bracket_groups=[{"income_max": None, "brackets": [{"up_to": None, "rate": "120"}]}],
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("100", str(resp.data))

    def test_global_version_is_not_editable_from_the_company_screen(self):
        global_version = self._get().data["versions"][0]
        resp = self.client.patch(
            f"/api/hr/tax-settings/{global_version['id']}/",
            {"annual_personal_exemption": "30000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عام", str(resp.data))

    def test_company_version_used_by_a_cycle_is_locked(self):
        created = self._post(valid_from="2027-01-01", annual_personal_exemption="0", bracket_groups=BRACKETS_10)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        resp = self.client.patch(
            f"/api/hr/tax-settings/{created.data['id']}/",
            {"annual_personal_exemption": "5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("احتساب", str(resp.data))

    def test_preview_returns_monthly_tax_from_the_engine(self):
        employee = self._employee(code="E902", basic="30000", insured=True, insurance_wage="30000")
        self._cycle()
        resp = self.client.get(f"/api/hr/tax-settings/?employee={employee.pk}&on=2027-01-31")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["scope"], "global")
        self.assertEqual(resp.data["monthly_tax"], "4690.73")
        self.assertEqual(resp.data["annual_personal_exemption"], "20000.0000")
