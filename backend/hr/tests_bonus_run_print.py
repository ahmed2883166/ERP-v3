"""ورقة طباعة دورة المكافآت: أربعة أعمدة للثابت وخمسة للنسبة.

أحمد (٢٦ ديسمبر ٢٠٢٦): الورقة تُطبع ليوقّعها الموظف — **الكود · اسم
الموظف · المستحق · التوقيع** لدورة المبلغ الثابت، ويسبق «المستحق» عمود
**الأساسي** في دورة «نسبة من الأساسي». بلا مسمى وظيفي وبلا أي عمود زائد،
والمجموع في آخر الورقة. والأساسي المطبوع هو أساسي وقت الدورة (لقطة
السطر) لا الراتب الحالي: زيادة الراتب بعد الاعتماد لا تغيّر ورقة موقّعة.
"""

import re
from decimal import Decimal

from rest_framework.test import APIClient

from hr.models import Employee, PayrollComponent
from hr.tests import HrTestBase


class BonusRunPrintTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-PRINT",
            name_ar="مكافأة اختبار الطباعة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )

    def _run(self, calculation, value, employees=()):
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": "دورة مكافآت الطباعة",
                "component": self.component.pk,
                "scope": "list",
                "employees": [employee.pk for employee in employees],
                "calculation": calculation,
                "value": value,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _add_line(self, run_id, employee, amount):
        resp = self.client.post(
            "/api/hr/bonus-lines/",
            {"run": run_id, "employee": employee.pk, "amount": amount},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def _sheet(self, run_id):
        resp = self.client.get(f"/api/hr/bonus-runs/{run_id}/print/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("text/html", resp["Content-Type"])
        return resp.content.decode()

    def _assert_columns_in_order(self, html, headers):
        """أعمدة صف الرأس نفسها بالترتيب، لا أول ظهور للكلمة في المستند.

        `html.index` على المستند كله كان يلتقط «التوقيع» من تعليق CSS فوق
        الجدول و«الأساسي» من سطر طريقة الاحتساب، فيقيس موضع نص لا موضع
        عمود. الفحص الآن على خلايا `<thead>` وحدها وبمساواة تامة: الترتيب
        والصياغة وعدد الأعمدة كلها محكومة، وأي عمود زائد يُسقط التست.
        """
        thead = html.split("<thead>", 1)[1].split("</thead>", 1)[0]
        cells = [
            re.sub(r"\s+", " ", cell).strip()
            for cell in re.findall(r"<th[^>]*>(.*?)</th>", thead, re.S)
        ]
        self.assertEqual(cells, list(headers), f"أعمدة الرأس اختلفت: {cells}")

    def _assert_no_extra_columns(self, html):
        """لا مسمى وظيفي ولا قسم ولا درجة ولا أي عمود خارج الأعمدة المتفق عليها."""
        for banned in ("المسمى", "الوظيفة", "القسم", "الإدارة", "الدرجة", "الفرع"):
            self.assertNotIn(banned, html)

    def test_fixed_sheet_has_four_columns_in_order_and_total(self):
        first = self._employee(code="E001", basic="30000")
        second = self._employee(code="E002", basic="20000")
        run_id = self._run("fixed", "0", (first, second))
        self._add_line(run_id, first, "500")
        self._add_line(run_id, second, "500")

        html = self._sheet(run_id)
        self.assertIn('dir="rtl"', html)
        self.assertIn("كشف مكافآت", html)
        self._assert_columns_in_order(html, ("الكود", "اسم الموظف", "المستحق", "التوقيع"))
        self._assert_no_extra_columns(html)
        # عمود الأساسي لا يظهر في دورة المبلغ الثابت.
        self.assertNotIn("الأساسي", html)
        # سطر لكل موظف وخانة توقيع فاضية لكل سطر.
        self.assertEqual(html.count('class="sign"'), 2)
        self.assertIn(first.code, html)
        self.assertIn(second.code, html)
        self.assertIn("500.00", html)
        self.assertIn("1,000.00", html)

    def test_percent_sheet_has_basic_column_and_snapshot(self):
        first = self._employee(code="E001", basic="10000")
        second = self._employee(code="E002", basic="5000")
        run_id = self._run("percent_basic", "10", (first, second))
        resp = self.approver_client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        html = self._sheet(run_id)
        self._assert_columns_in_order(html, ("الكود", "اسم الموظف", "الأساسي", "المستحق", "التوقيع"))
        self._assert_no_extra_columns(html)
        self.assertEqual(html.count('class="sign"'), 2)
        # الأساسي ثم المستحق (١٠٪) لكل موظف.
        self.assertIn("10,000.00", html)
        self.assertIn("5,000.00", html)
        self.assertIn("1,000.00", html)
        self.assertIn("500.00", html)
        # المجموع في آخر الورقة: إجمالي الأساسي وإجمالي المستحق.
        self.assertIn("15,000.00", html)
        self.assertIn("1,500.00", html)

        # زيادة الراتب بعد الاعتماد لا تغيّر الأساسي المطبوع (لقطة السطر).
        Employee.objects.filter(pk=first.pk).update(basic_salary=Decimal("20000"))
        html_after = self._sheet(run_id)
        self.assertIn("10,000.00", html_after)
        self.assertNotIn("20,000.00", html_after)

    def test_percent_manual_line_without_snapshot_derives_basic(self):
        """سطر أُدخل يدويًا في دورة نسبة: الأساسي يُشتق من المبلغ والنسبة."""
        employee = self._employee(code="E003", basic="10000")
        run_id = self._run("percent_basic", "20")
        self._add_line(run_id, employee, "300")

        html = self._sheet(run_id)
        # ٣٠٠ ÷ ٢٠٪ = ١٫٥٠٠ — الرقم الذي يطابق «الأساسي × النسبة = المستحق».
        self.assertIn("1,500.00", html)
        self.assertIn("300.00", html)

    def test_draft_sheet_is_marked_as_draft(self):
        employee = self._employee(code="E004", basic="10000")
        run_id = self._run("fixed", "0", (employee,))
        self._add_line(run_id, employee, "250")
        html = self._sheet(run_id)
        self.assertIn("مسودة", html)
        self.assertIn("250.00", html)
