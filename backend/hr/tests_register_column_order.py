"""ترتيب أعمدة كشف المرتبات كما حدّده أحمد (٢٨/١٢) — تست من البوابة.

الترتيب المتفق عليه:
  اسم الموظف · الأجر الأساسي · الأجر التأميني (مرجعي) · بنود الاستحقاق ·
  حصة صاحب العمل · إجمالي الاستحقاق (= الأساسي + الاستحقاقات + حصة صاحب
  العمل) · [استقطاعات] حصة صاحب العمل · حصة العامل · الضرائب · السلف · باقي
  بنود الاستقطاع · إجمالي الاستقطاع · [تسوية ضريبية] · الصافي · التوقيع.

الفحص على رؤوس أعمدة الصفحة المطبوعة نفسها (HTML)، لا على قائمة في الكود:
أي إعادة ترتيب في القالب أو في `payslip_register_payload` تكسره.
"""

import datetime
import re
from decimal import Decimal

from accounting.services import get_account
from hr.models import EmployeeComponent, PayrollComponent
from hr.payslips import payslip_register_payload
from hr.tests import HrTestBase


class RegisterColumnOrderTests(HrTestBase):
    def _headers(self, html: str) -> list[str]:
        cells = re.findall(r"<th[^>]*>(.*?)</th>", html, flags=re.S)
        # الخلية قد تحمل وسمًا داخلها (صف الرأس) — نأخذ نصها وحده.
        return [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell)).strip() for cell in cells]

    def _deduction_component(self) -> PayrollComponent:
        """بند استقطاع من عند المستخدم — لا يبدأ بـ`LOAN-` فلا يُدمج في «السلف»."""
        return PayrollComponent.objects.create(
            company=self.company,
            code="DED-MISC",
            name_ar="خصم متنوع",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("250"),
            expense_account=get_account(self.company, "6200"),
        )

    def _build(self):
        employee = self._employee(code="E002", basic="12000")
        component = self._deduction_component()
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("250"),
            effective_from=datetime.date(2026, 1, 1),
        )
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        return cycle_id

    def _assert_order(self, headers: list[str], *labels: str) -> None:
        cursor = 0
        for label in labels:
            self.assertIn(label, headers[cursor:], f"{label} مش في مكانه — الرؤوس: {headers}")
            cursor = headers.index(label, cursor) + 1

    def test_header_order_matches_the_agreed_shape(self):
        cycle_id = self._build()
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/register/")
        self.assertEqual(resp.status_code, 200, resp.content)
        headers = self._headers(resp.content.decode())

        self._assert_order(
            headers,
            "اسم الموظف",
            "الأجر الأساسي",
            "الأجر التأميني",
            # حصة صاحب العمل مرة كاستحقاق تدخل الإجمالي…
            "حصة صاحب العمل",
            "إجمالي الاستحقاق",
            # …ومرة كأول عمود استقطاع يخصمها، فالصف يقفل بلا سطر مستتر.
            "حصة صاحب العمل",
            "حصة العامل",
            "الضرائب",
            "خصم متنوع",
            "إجمالي الاستقطاع",
            "الصافي",
            "التوقيع",
        )

    def test_net_equals_gross_minus_deductions(self):
        """صيغة الصف: الصافي = إجمالي الاستحقاق − إجمالي الاستقطاع (− التسوية)."""
        cycle_id = self._build()
        payload = payslip_register_payload(self._cycle_model(cycle_id))
        row = next(item for item in payload["rows"] if item["code"] == "E002")

        def money(value):
            return Decimal(str(value).replace(",", ""))

        self.assertEqual(
            money(row["earnings_total"]) - money(row["deductions_total"]),
            money(row["net"]),
        )
        # حصة صاحب العمل داخلة في الإجمالي وفي الاستقطاع، مش سطر مستتر.
        self.assertGreater(money(row["employer_share"]), Decimal("0"))
        self.assertEqual(
            money(row["basic"]) + money(row["allowances_total"]) + money(row["employer_share"]),
            money(row["earnings_total"]),
        )
        self.assertGreaterEqual(money(row["deductions_total"]), money(row["employer_share"]))

    def test_old_deduction_headers_are_gone(self):
        """العناوين القديمة «تأمينات» و«ضريبة» ما ترجعش تاني في الكشف."""
        cycle_id = self._build()
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/register/")
        headers = self._headers(resp.content.decode())

        self.assertNotIn("تأمينات", headers)
        self.assertNotIn("ضريبة", headers)
        self.assertIn("حصة العامل", headers)
        self.assertIn("الضرائب", headers)

    def _cycle_model(self, cycle_id):
        from hr.models import PayrollCycle

        return PayrollCycle.objects.get(pk=cycle_id)
