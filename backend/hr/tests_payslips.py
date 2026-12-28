"""قسائم الرواتب وملف التحويل البنكي لدورة مرتبات.

كل مسار: بيانات القسيمة من نتيجة الاحتساب، صفحة الطباعة، ملف Excel/CSV،
فحص الآيبان، نطاق الفرع، الصلاحية، وأثر التدقيق على تنزيل الملف البنكي.
"""

import datetime
import io
import re
from decimal import Decimal

from django.test import override_settings

from openpyxl import load_workbook

from audit.models import AuditLog
from core.models import Branch, User
from hr.models import (
    Employee,
    EmployeeLoan,
    LoanInstallment,
    PayrollCycle,
    PayrollResult,
    PayrollResultLine,
)
from hr.services import change_employee_salary
from hr.payslips import (
    BANK_HEADERS,
    REFERENCE_EMPTY,
    REFERENCE_IBAN,
    REFERENCE_INVALID,
    REFERENCE_LOCAL,
    check_bank_reference,
)
from hr.tests import HrTestBase
from permissions.models import Role
from permissions.services import assign_role


def make_iban(country: str, bban: str) -> str:
    """آيبان صالح ببناء خانتي التحقق (mod-97) — للاختبار لا للتشغيل."""
    rearranged = bban + country + "00"
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    check = 98 - (int(digits) % 97)
    return f"{country}{check:02d}{bban}"


EG_IBAN = make_iban("EG", "0019000500000000026318000")
SA_IBAN = make_iban("SA", "80000000608010167519")


def _branch_limited_user(test, username, branch):
    """دور بصلاحيات hr فقط — بلا core:branch_all، فالمستخدم محدود بفرعه."""
    role = Role.objects.create(company=test.company, code=f"hr_{username}", name_ar=username)
    from permissions.models import Permission, RolePermission

    for permission in Permission.objects.filter(module__code="hr"):
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.HR, company=test.company, branch=branch
    )
    assign_role(user, role, test.company, branch)
    return user


class IbanValidationTests(HrTestBase):
    def test_valid_egyptian_and_saudi_ibans(self):
        self.assertEqual(check_bank_reference(EG_IBAN)["status"], REFERENCE_IBAN)
        self.assertEqual(check_bank_reference(SA_IBAN)["status"], REFERENCE_IBAN)

    def test_iban_accepted_with_spaces_and_lowercase(self):
        spaced = " ".join(EG_IBAN[i : i + 4] for i in range(0, len(EG_IBAN), 4)).lower()
        result = check_bank_reference(spaced)
        self.assertEqual(result["status"], REFERENCE_IBAN)
        self.assertEqual(result["value"], EG_IBAN)

    def test_wrong_check_digits_rejected(self):
        broken = EG_IBAN[:2] + ("01" if EG_IBAN[2:4] != "01" else "02") + EG_IBAN[4:]
        result = check_bank_reference(broken)
        self.assertEqual(result["status"], REFERENCE_INVALID)
        self.assertIn("mod-97", result["reason"])

    def test_wrong_length_rejected(self):
        result = check_bank_reference(EG_IBAN[:-1])
        self.assertEqual(result["status"], REFERENCE_INVALID)
        self.assertIn("29", result["reason"])

    def test_unknown_country_rejected(self):
        result = check_bank_reference("XX" + EG_IBAN[2:])
        self.assertEqual(result["status"], REFERENCE_INVALID)
        self.assertIn("XX", result["reason"])

    def test_local_account_number_accepted_without_iban_check(self):
        result = check_bank_reference("1234-5678-9012")
        self.assertEqual(result["status"], REFERENCE_LOCAL)
        self.assertEqual(result["value"], "123456789012")

    def test_short_local_number_rejected(self):
        self.assertEqual(check_bank_reference("123")["status"], REFERENCE_INVALID)

    def test_empty_reference(self):
        self.assertEqual(check_bank_reference("")["status"], REFERENCE_EMPTY)
        self.assertEqual(check_bank_reference(None)["status"], REFERENCE_EMPTY)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayslipDataTests(HrTestBase):
    def _bank_employee(self, code="E002", iban=EG_IBAN, name="موظف بنكي"):
        employee = self._employee(code=code, basic="12000")
        employee.full_name_ar = name
        employee.payment_method = "bank"
        employee.bank_name = "البنك الأهلي المصري"
        employee.bank_account = iban
        employee.save(update_fields=["full_name_ar", "payment_method", "bank_name", "bank_account"])
        return employee

    def test_payslip_totals_match_saved_payroll_result(self):
        employee = self._bank_employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(len(data["payslips"]), 1)
        payslip = data["payslips"][0]
        self.assertEqual(payslip["employee"]["code"], "E002")
        self.assertEqual(payslip["employee"]["name"], "موظف بنكي")
        self.assertEqual(payslip["totals"]["net"], f"{Decimal(result.net_pay):,.2f}")
        # الأساسي في رأس القسيمة لا سطرًا بين بنود الاستحقاق (قرار أحمد ٢٧/١٢)،
        # ومبلغه هو مبلغ سطر BASIC نفسه.
        self.assertEqual(payslip["basic_line"]["code"], "BASIC")
        self.assertIn("الراتب الأساسي", payslip["basic_line"]["name"])
        self.assertNotIn("BASIC", [line["code"] for line in payslip["earnings"]])
        # إجمالي الاستحقاقات المعروض = **مجموع الصفوف الظاهرة** تحته بالحرف،
        # والأساسي خارج المجموع لأنه في الرأس لا صفًا (قرار ٢٧/١٢): من يجمع
        # العمود بيلاقي نفس الرقم، ومعه الأساسي يوصل لإجمالي نتيجة الاحتساب.
        basic_amount = Decimal(str(payslip["basic_line"]["amount"]).replace(",", ""))
        earnings_sum = sum(
            (Decimal(str(line["amount"]).replace(",", "")) for line in payslip["earnings"]),
            Decimal("0"),
        )
        self.assertEqual(earnings_sum, Decimal(str(payslip["totals"]["earnings"]).replace(",", "")))
        self.assertEqual(basic_amount + earnings_sum, Decimal(result.earnings_total).quantize(Decimal("0.01")))
        deductions_sum = sum(
            (Decimal(str(line["amount"]).replace(",", "")) for line in payslip["deductions"]),
            Decimal("0"),
        )
        self.assertEqual(deductions_sum, Decimal(str(payslip["totals"]["deductions"]).replace(",", "")))
        self.assertEqual(deductions_sum, Decimal(result.employee_deductions_total).quantize(Decimal("0.01")))
        # وصيغة الصافي: الأساسي + الاستحقاقات − الاستقطاعات.
        self.assertEqual(
            basic_amount + earnings_sum - deductions_sum,
            Decimal(result.net_pay).quantize(Decimal("0.01")),
        )
        # بيانات الشركة والدورة في الحزمة.
        self.assertEqual(data["company"]["name"], self.company.name)
        self.assertEqual(data["cycle"]["id"], cycle_id)
        self.assertIn(str(cycle_id), data["cycle"]["label"])

    def test_partial_month_basic_line_is_the_prorated_amount_and_reconciles(self):
        """شهر جزئي: الأساسي في الرأس = المحتسب بأيام الاستحقاق، ويجمع للإجمالي.

        الأساسي كان ولا يزال **المحتسب فعلًا** (basic_salary_snapshot) لا الراتب
        الكامل — انظر hr/tests.py (30000 × 28/30 = 28000). الفحص هنا يثبت أن
        نقله إلى رأس القسيمة لم يغيّر رقمًا: مبلغه + بنود الاستحقاق = إجمالي
        الاستحقاقات بالقرش.
        """
        employee = self._bank_employee()
        employee.hire_date = datetime.date(2027, 1, 15)  # منتصف شهر الدورة
        employee.save(update_fields=["hire_date"])
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)

        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 200, resp.content)
        payslip = resp.json()["payslips"][0]

        def amount(value):
            return Decimal(str(value).replace(",", ""))

        basic = amount(payslip["basic_line"]["amount"])
        self.assertEqual(basic, Decimal(result.basic_salary_snapshot).quantize(Decimal("0.01")))
        self.assertEqual(basic, amount(payslip["totals"]["basic"]))
        earnings_lines = sum((amount(line["amount"]) for line in payslip["earnings"]), Decimal("0"))
        # الإجمالي المعروض = مجموع الصفوف، والأساسي في الرأس لا داخله:
        # الأساسي المحتسب (28/30) + بنود الاستحقاق = إجمالي نتيجة الاحتساب.
        self.assertEqual(earnings_lines, amount(payslip["totals"]["earnings"]))
        self.assertEqual(basic + earnings_lines, Decimal(result.earnings_total).quantize(Decimal("0.01")))

    def _payslip(self, cycle_id):
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()["payslips"][0]

    @staticmethod
    def _money(value):
        return Decimal(str(value).replace(",", ""))

    def test_employer_share_shows_in_both_tables_without_moving_the_net(self):
        """حصة صاحب العمل سطرين متساويين: تزيد الطرفين، والصافي كما هو."""
        employee = self._bank_employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        payslip = self._payslip(cycle_id)

        share = self._money(payslip["totals"]["employer_share"])
        self.assertGreater(share, Decimal("0"))
        self.assertTrue(payslip["has_employer_share"])
        self.assertEqual(share, Decimal(result.employer_share_total).quantize(Decimal("0.01")))

        earnings = self._money(payslip["totals"]["earnings"])
        deductions = self._money(payslip["totals"]["deductions"])
        shown_earnings = self._money(payslip["totals"]["earnings_with_employer"])
        shown_deductions = self._money(payslip["totals"]["deductions_with_employer"])
        self.assertEqual(shown_earnings, earnings + share)
        self.assertEqual(shown_deductions, deductions + share)
        # الصافي لم يتحرك بالقرش: الزيادة في الطرفين متساوية، والأساسي
        # (في الرأس) داخل الصافي — الصافي = الأساسي + الاستحقاقات − الاستقطاعات.
        basic = self._money(payslip["basic_line"]["amount"])
        self.assertEqual(basic + shown_earnings - shown_deductions, self._money(payslip["totals"]["net"]))
        self.assertEqual(self._money(payslip["totals"]["net"]), Decimal(result.net_pay).quantize(Decimal("0.01")))
        # والمجاميع المعروضة = مجموع سطورها (سطر حصة صاحب العمل داخل الجدول).
        rows_earnings = sum((self._money(line["amount"]) for line in payslip["earnings"]), Decimal("0")) + share
        rows_deductions = sum((self._money(line["amount"]) for line in payslip["deductions"]), Decimal("0")) + share
        self.assertEqual(rows_earnings, shown_earnings)
        self.assertEqual(rows_deductions, shown_deductions)

    def test_employer_share_display_does_not_touch_payroll_lines_or_tax(self):
        """العرض لا يضيف سطرًا إلى نتيجة الاحتساب ولا يغيّر الضريبة."""
        employee = self._bank_employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        lines_before = sorted(result.lines.values_list("code_snapshot", "amount"))
        payslip = self._payslip(cycle_id)

        # لا سطر حصة صاحب العمل مكرر في بنود الاستحقاق/الاستقطاع بالـpayload.
        self.assertNotIn("INS-EMPR", [line["code"] for line in payslip["earnings"]])
        self.assertNotIn("INS-EMPR", [line["code"] for line in payslip["deductions"]])
        # والنتيجة نفسها لم تتغيّر بعد بناء القسيمة.
        self.assertEqual(sorted(result.lines.values_list("code_snapshot", "amount")), lines_before)
        # الضريبة المعروضة = الضريبة المحسوبة بالقرش.
        tax_line = result.lines.filter(code_snapshot="TAX").first()
        self.assertIsNotNone(tax_line)
        shown_tax = next(line for line in payslip["deductions"] if line["code"] == "TAX")
        self.assertEqual(self._money(shown_tax["amount"]), Decimal(tax_line.amount).quantize(Decimal("0.01")))

    def test_insurance_lines_are_computed_on_the_insured_wage(self):
        """حصتا العامل والشركة على الأجر التأميني لا على الأساسي."""
        # تغيير الأساسي يمرّ من خدمة تغيير الراتب وحدها: الكتابة المباشرة
        # على basic_salary مرفوضة في Employee.save (حفظ الأثر التاريخي).
        employee = self._bank_employee()  # الأساسي 12,000
        change_employee_salary(
            employee,
            "20000",
            datetime.date(2026, 12, 1),
            "raise",
            reason="تست حساب التأمينات على الأجر التأميني",
            actor=self.user,
        )
        employee.refresh_from_db()
        employee.insurance_wage = Decimal("9000")
        employee.save(update_fields=["insurance_wage"])
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)

        insurance = (self.ruleset.configuration or {}).get("insurance") or {}
        rate = Decimal(str(insurance["employee_rate"]))
        minimum = Decimal(str(insurance.get("min_base") or 0))
        maximum = Decimal(str(insurance.get("max_base") or 0))
        base = employee.insurance_wage
        if minimum:
            base = max(base, minimum)
        if maximum:
            base = min(base, maximum)
        expected = (base * rate / Decimal("100")).quantize(Decimal("0.01"))

        line = result.lines.filter(code_snapshot="INS-EMP").first()
        self.assertIsNotNone(line)
        self.assertEqual(Decimal(line.amount).quantize(Decimal("0.01")), expected)
        # ولو حُسبت على الأساسي (20,000) لكانت أكبر — الفحص يفرّق بينهما.
        self.assertLess(Decimal(line.amount), (employee.basic_salary * rate / Decimal("100")).quantize(Decimal("0.01")))

    def test_register_shows_tax_settlement_column_and_the_row_formula_closes(self):
        """شهر التسوية الضريبية: عمود مستقل بإشارته، وصيغة الصف تقفل بالقرش.

        الصافي (`result.net_pay`) يشمل سطر `TAX-SETTLE`، وأعمدة الكشف لا
        تحمله؛ فبلا عمود له تنكسر الصيغة في شهر التسوية (خصم أو ردّ).
        """
        from hr.payslips import payslip_register_payload

        deducted = self._bank_employee(code="E002", name="موظف عليه خصم")
        refunded = self._bank_employee(code="E003", name="موظف له ردّ")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        # سطر تسوية استقطاع 1,500 لموظف، وردّ 800 لآخر — كما ينتجهما المحرك.
        for employee, kind, amount in (
            (deducted, "deduction", Decimal("1500.00")),
            (refunded, "earning", Decimal("800.00")),
        ):
            result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
            PayrollResultLine.objects.create(
                result=result,
                code_snapshot="TAX-SETTLE",
                name_snapshot="تسوية ضريبية (خصم/ردّ)",
                kind_snapshot=kind,
                amount=amount,
                calculation_snapshot={"annual_settlement": True, "annual_adjustment": str(amount)},
            )
            if kind == "deduction":
                result.employee_deductions_total = result.employee_deductions_total + amount
                result.net_pay = result.net_pay - amount
            else:
                result.earnings_total = result.earnings_total + amount
                result.net_pay = result.net_pay + amount
            result.save(update_fields=["earnings_total", "employee_deductions_total", "net_pay"])

        cycle = PayrollCycle.objects.get(pk=cycle_id)
        register = payslip_register_payload(cycle)
        payslips = {
            slip["employee"]["code"]: slip
            for slip in self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/").json()["payslips"]
        }

        # ١) العمود ظهر لأن فيه تسوية، وفي صف الإجماليات مكانه محسوب.
        self.assertTrue(register["has_tax_settlement"])
        self.assertEqual(
            len(register["totals_cells"]),
            10 + len(register["earnings_columns"]) + len(register["deduction_columns"]),
        )
        self.assertEqual(self._money(register["totals"]["tax_settlement"]), Decimal("700.00"))

        for row in register["rows"]:
            slip = payslips[row["code"]]
            # ٢) صافي الكشف = صافي القسيمة لنفس الموظف، بالقرش.
            self.assertEqual(row["net"], slip["totals"]["net"])
            self.assertEqual(row["tax_settlement"], slip["totals"]["tax_settlement"])
            # ٣) الصيغة: إجمالي الاستحقاق − إجمالي الاستقطاع − التسوية = الصافي.
            #    إجمالي الاستحقاق صار يشمل الأساسي وحصة صاحب العمل (قرار ٢٨/١٢)،
            #    فحصتها تُطرح هنا صراحة.
            self.assertEqual(
                self._money(row["earnings_total"])
                - self._money(row["deductions_total"])
                - self._money(row["tax_settlement"]),
                self._money(row["net"]),
            )

        by_code = {row["code"]: row for row in register["rows"]}
        # الخصم موجب والردّ سالب — بالإشارة التي تقفل بها الصيغة.
        self.assertEqual(self._money(by_code["E002"]["tax_settlement"]), Decimal("1500.00"))
        self.assertEqual(self._money(by_code["E003"]["tax_settlement"]), Decimal("-800.00"))
        # وصف الإجماليات: صافي الإجمالي = مجموع صافي الصفوف.
        self.assertEqual(
            self._money(register["totals"]["net"]),
            sum((self._money(row["net"]) for row in register["rows"]), Decimal("0")),
        )

    def test_register_totals_row_cells_align_with_the_header_columns(self):
        """خلية بخلية: صف الإجماليات تحت عموده بالحرف في شهر التسوية.

        الاختبارات التانية بتعدّ الخلايا وبتحسب المجاميع، فما كانتش هتمسك
        صفًا مقلوبًا: التسوية وحصة صاحب العمل كانا متبادلين في الصف الأخير.
        """
        from django.template.loader import render_to_string

        from hr.payslips import payslip_register_payload

        employee = self._bank_employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="deduction",
            amount=Decimal("1500.00"),
            calculation_snapshot={"annual_settlement": True, "annual_adjustment": "1500.00"},
        )
        result.employee_deductions_total = result.employee_deductions_total + Decimal("1500.00")
        result.net_pay = result.net_pay - Decimal("1500.00")
        result.save(update_fields=["employee_deductions_total", "net_pay"])

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        html = render_to_string("hr/payslip_register.html", register)

        header = [re.sub(r"<[^>]+>", "", cell).strip() for cell in re.findall(r"<th[^>]*>(.*?)</th>", html, re.S)]
        footer_html = re.search(r"<tfoot>(.*?)</tfoot>", html, re.S).group(1)
        footer = [
            re.sub(r"<[^>]+>", "", cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", footer_html, re.S)
        ]

        # نفس عدد الأعمدة، ولا خلية إجماليات بلا عمود.
        self.assertEqual(len(header), len(footer), (header, footer))
        by_column = dict(zip(header, footer, strict=True))

        # كل رقم إجمالي تحت عموده بالحرف — والتبديل بين التسوية والحصة يفشل هنا.
        self.assertEqual(by_column["الأجر الأساسي"], register["totals"]["basic"])
        self.assertEqual(by_column["إجمالي الاستحقاق"], register["totals"]["earnings_total"])
        self.assertEqual(by_column["إجمالي الاستقطاع"], register["totals"]["deductions_total"])
        self.assertEqual(by_column["تسوية ضريبية (خصم/ردّ)"], register["totals"]["tax_settlement"])
        self.assertEqual(by_column["حصة صاحب العمل"], register["totals"]["employer_share"])
        self.assertEqual(by_column["الصافي"], register["totals"]["net"])
        # الأجر التأميني مرجعي: عموده موجود، وخلية إجمالياته فارغة (قرار ٢٨/١٢).
        self.assertIn("الأجر التأميني", header)
        self.assertEqual(by_column["الأجر التأميني"], "")
        # حصة صاحب العمل عمود في الطرفين: استحقاق واستقطاع، وبنفس المبلغ.
        self.assertEqual(register["totals"]["deductions"]["GROUP-EMPLOYER-SHARE"], register["totals"]["employer_share"])
        # والترتيب المتفق عليه: الأساسي ← التأميني ← الاستحقاقات ← حصة صاحب
        # العمل ← إجمالي الاستحقاق ← الاستقطاعات ← التسوية ← الصافي.
        self.assertLess(header.index("الأجر الأساسي"), header.index("الأجر التأميني"))
        self.assertLess(header.index("الأجر التأميني"), header.index("حصة صاحب العمل"))
        self.assertLess(header.index("حصة صاحب العمل"), header.index("إجمالي الاستحقاق"))
        self.assertLess(header.index("إجمالي الاستحقاق"), header.index("إجمالي الاستقطاع"))
        self.assertLess(header.index("إجمالي الاستقطاع"), header.index("تسوية ضريبية (خصم/ردّ)"))
        self.assertLess(header.index("تسوية ضريبية (خصم/ردّ)"), header.index("الصافي"))

    def test_register_rows_match_payslips_and_totals_are_the_column_sums(self):
        """كشف المرتبات: نفس أرقام القسيمة بالقرش، والمجاميع = مجموع الأعمدة."""
        from hr.payslips import payslip_register_payload

        self._bank_employee(code="E002", name="موظف أول")
        self._bank_employee(code="E003", name="موظف تاني")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        cycle = PayrollCycle.objects.get(pk=cycle_id)

        register = payslip_register_payload(cycle)
        payslips = {
            slip["employee"]["code"]: slip
            for slip in self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/").json()["payslips"]
        }

        self.assertEqual(register["count"], 2)
        self.assertEqual(len(register["rows"]), 2)
        # عدد الخلايا = اسم + أساسي + أجر تأميني + بنود الاستحقاق + حصة صاحب
        # العمل + إجمالي الاستحقاق + بنود الاستقطاع + إجماليها + سطر خصم حصة
        # صاحب العمل + الصافي + التوقيع.
        expected_cells = 9 + len(register["earnings_columns"]) + len(register["deduction_columns"])
        self.assertEqual(len(register["totals_cells"]), expected_cells)
        # دورة عادية بلا تسوية ضريبية: العمود لا يظهر أصلًا.
        self.assertFalse(register["has_tax_settlement"])

        for row in register["rows"]:
            slip = payslips[row["code"]]
            # ١) صافي الكشف = صافي القسيمة لنفس الموظف ونفس الدورة، بالقرش.
            self.assertEqual(row["net"], slip["totals"]["net"])
            self.assertEqual(row["basic"], slip["basic_line"]["amount"])
            self.assertEqual(row["employer_share"], slip["totals"]["employer_share"])
            # ٢) إجمالي الاستحقاق = الأساسي + بنود الاستحقاق + حصة صاحب العمل
            #    (قرار ٢٨/١٢)، وإجمالي الاستقطاع = بنود الاستقطاع وحدها.
            self.assertEqual(
                self._money(row["earnings_total"]),
                self._money(row["basic"])
                + sum((self._money(cell) for cell in row["earnings_cells"] if cell), Decimal("0"))
                + self._money(row["employer_share"]),
            )
            self.assertEqual(
                self._money(row["deductions_total"]),
                sum((self._money(cell) for cell in row["deduction_cells"] if cell), Decimal("0")),
            )
            # ٣) صيغة الصف: الصافي = إجمالي الاستحقاق − حصة صاحب العمل −
            #    إجمالي الاستقطاع − التسوية الضريبية. الأساسي داخل الإجمالي،
            #    وإلا خرج الكشف بمرتب ناقص.
            self.assertEqual(
                self._money(row["earnings_total"])
                - self._money(row["deductions_total"])
                - self._money(row["tax_settlement"]),
                self._money(row["net"]),
            )
            self.assertEqual(self._money(row["tax_settlement"]), Decimal("0.00"))

        # صف الإجماليات = مجموع الأعمدة.
        self.assertEqual(
            self._money(register["totals"]["net"]),
            sum((self._money(row["net"]) for row in register["rows"]), Decimal("0")),
        )
        self.assertEqual(
            self._money(register["totals"]["earnings_total"]),
            sum((self._money(row["earnings_total"]) for row in register["rows"]), Decimal("0")),
        )
        self.assertEqual(
            self._money(register["totals"]["basic"]),
            sum((self._money(row["basic"]) for row in register["rows"]), Decimal("0")),
        )

    def test_register_print_page_renders_one_row_per_employee(self):
        self._bank_employee(code="E002", name="موظف أول")
        self._bank_employee(code="E003", name="موظف تاني")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/register/")

        self.assertEqual(resp.status_code, 200, resp.content)
        html = resp.content.decode()
        self.assertIn("كشف مرتبات", html)
        self.assertIn("موظف أول", html)
        self.assertIn("موظف تاني", html)
        self.assertIn("الإجمالي", html)

    def test_draft_cycle_has_no_payslips(self):
        cycle_id = self._cycle()
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("احسب الدورة", str(resp.json()))

    def test_single_employee_filter(self):
        first = self._bank_employee(code="E002", name="الأول")
        self._bank_employee(code="E003", name="الثاني")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/?employee={first.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        payslips = resp.json()["payslips"]
        self.assertEqual(len(payslips), 1)
        self.assertEqual(payslips[0]["employee"]["name"], "الأول")

    def test_loan_balance_after_cycle(self):
        employee = self._bank_employee()
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-1",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        LoanInstallment.objects.create(loan=loan, due_date=datetime.date(2027, 1, 15), amount=Decimal("1000"))
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        payslip = resp.json()["payslips"][0]
        self.assertEqual(payslip["loan_deducted"], "1,000.00")
        # 6000 مستحق - 1000 خُصمت هذه الدورة = 5000 بعدها.
        self.assertEqual(payslip["loan_remaining"], "5,000.00")
        self.assertTrue(payslip["has_loan"])

    def test_loan_balance_not_deducted_twice_after_payment(self):
        employee = self._bank_employee()
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-2",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        LoanInstallment.objects.create(loan=loan, due_date=datetime.date(2027, 1, 15), amount=Decimal("1000"))
        self._fund("500000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("5000"))
        payslip = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/").json()["payslips"][0]
        # الصرف خصم الرصيد فعلًا؛ القسيمة لا تخصمه مرة ثانية.
        self.assertEqual(payslip["loan_remaining"], "5,000.00")

    # ————— ترتيب أعمدة الكشف (قرار ٢٨/١٢) —————

    def _bonus_component(self, code="BONUS-EX", name="مكافأة"):
        from accounting.services import get_account
        from hr.models import PayrollComponent

        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
            expense_account=get_account(self.company, "6200"),
            # بلا ضريبة مكافأة: الاختبار على شكل الكشف لا على حساب الضريبة.
            affects_taxable_base=False,
            tax_exemption_reference="تست: مكافأة معفاة",
        )

    def _approved_bonus_run(self, cycle, component, employee, title, amount):
        from django.utils import timezone

        from hr.models import BonusLine, BonusRun

        run = BonusRun.objects.create(
            company=self.company,
            title=title,
            component=component,
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.FIXED,
            value=Decimal(amount),
            status=BonusRun.Status.APPROVED,
            created_by=self.approver,
            approved_by=self.approver,
            approved_at=timezone.now(),
            target_period_start=cycle.period_start,
            target_period_end=cycle.period_end,
        )
        run.employees.add(employee)
        BonusLine.objects.create(run=run, employee=employee, amount=Decimal(amount))
        return run

    def test_register_keeps_each_item_when_two_lines_share_the_same_code(self):
        """دورتان مكافآت على نفس البند = سطران بنفس الكود: عمودان لا عمود.

        كانت الخلية تُبنى من قاموس بالكود، فالسطر الثاني يغطي على الأول:
        الكشف كان يطلع ناقصًا بمقدار المكافأة الأولي والصافي في الصف لا يقفل.
        """
        from hr.payslips import payslip_register_payload
        from hr.services import calculate_payroll_cycle

        employee = self._employee(code="E002", basic="10000", insurance_wage="10000")
        cycle = PayrollCycle.objects.get(pk=self._cycle())
        component = self._bonus_component()
        self._approved_bonus_run(cycle, component, employee, "رمضان", "1000")
        self._approved_bonus_run(cycle, component, employee, "نهاية السنة", "500")
        calculate_payroll_cycle(cycle.pk, actor=self.user)

        result = PayrollResult.objects.get(cycle=cycle, employee=employee)
        # المحرك نفسه كتب السطرين بنفس الكود — العيب في الكشف لا في الاحتساب.
        bonus_codes = list(result.lines.filter(code_snapshot=component.code).values_list("name_snapshot", flat=True))
        self.assertEqual(len(bonus_codes), 2, bonus_codes)

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle.pk))
        bonus_columns = [column for column in register["earnings_columns"] if column["code"] == component.code]
        self.assertEqual(len(bonus_columns), 2, register["earnings_columns"])
        row = next(item for item in register["rows"] if item["code"] == "E002")
        bonus_cells = [
            self._money(cell)
            for column, cell in zip(register["earnings_columns"], row["earnings_cells"], strict=True)
            if column["code"] == component.code
        ]
        # كل مكافأة بمبلغها في عمودها — لا دمج ولا سطر يغطي على التاني.
        self.assertEqual(sorted(bonus_cells), [Decimal("500.00"), Decimal("1000.00")])
        self.assertEqual(self._money(row["allowances_total"]), Decimal("1500.00"))
        # وصيغة الصف تقفل بالقرش، وصافي الكشف = صافي القسيمة.
        # حصة صاحب العمل داخل إجمالي الاستقطاع: طرحها مرة ثانية كان بيخصمها مرتين.
        self.assertEqual(
            self._money(row["earnings_total"]) - self._money(row["deductions_total"]),
            self._money(row["net"]),
        )
        payslip = self.client.get(f"/api/hr/payroll-cycles/{cycle.pk}/payslips/").json()["payslips"][0]
        self.assertEqual(row["net"], payslip["totals"]["net"])

    def test_register_gross_is_basic_plus_allowances_plus_employer_share(self):
        """إجمالي الاستحقاق = الأساسي + الاستحقاقات + حصة صاحب العمل (قرار ٢٨/١٢).

        ورقم الأساسي وحده يطابق `earnings_total` في شاشة دورة المرتبات بعد
        استبعاد الحصة — فمافيش رقمين مختلفين لنفس الاسم.
        """
        from hr.payslips import payslip_register_payload

        employee = self._bank_employee(code="E002", name="موظف مؤمن")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        row = next(item for item in register["rows"] if item["code"] == "E002")

        self.assertGreater(result.employer_share_total, Decimal("0"))
        self.assertTrue(register["employer_share_in_gross"])
        self.assertEqual(
            self._money(row["earnings_total"]),
            self._money(row["basic"]) + self._money(row["allowances_total"]) + self._money(row["employer_share"]),
        )
        # رقم شاشة دورة المرتبات (`earnings_total`) = الإجمالي ناقص الحصة.
        self.assertEqual(
            self._money(row["earnings_total"]) - self._money(row["employer_share"]),
            Decimal(result.earnings_total).quantize(Decimal("0.01")),
        )
        # وصف الإجماليات = مجموع الصفوف لكل عمود، وإجمالي الاستحقاق كذلك.
        self.assertEqual(
            self._money(register["totals"]["earnings_total"]),
            sum((self._money(item["earnings_total"]) for item in register["rows"]), Decimal("0")),
        )

    def test_payslip_and_register_agree_to_the_piastre(self):
        """القسيمة والكشف: نفس المجاميع والصافي لكل موظف — اختبار إلزامي (٢٨/١٢)."""
        from hr.payslips import payslip_register_payload

        insured = self._bank_employee(code="E002", name="موظف مؤمن")
        plain = self._employee(code="E003", basic="8000", insured=False, insurance_wage="0")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        cycle = PayrollCycle.objects.get(pk=cycle_id)
        register = payslip_register_payload(cycle)
        by_code = {row["code"]: row for row in register["rows"]}
        payslips = {
            slip["employee"]["code"]: slip
            for slip in self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/").json()["payslips"]
        }

        for employee in (insured, plain):
            row = by_code[employee.code]
            grouped = payslips[employee.code]["grouped"]
            self.assertEqual(self._money(grouped["basic"]), self._money(row["basic"]))
            self.assertEqual(self._money(grouped["earnings_total"]), self._money(row["earnings_total"]))
            self.assertEqual(self._money(grouped["deductions_total"]), self._money(row["deductions_total"]))
            self.assertEqual(self._money(grouped["net"]), self._money(row["net"]))
            self.assertEqual(
                self._money(grouped["employer_share"]),
                self._money(row["employer_share"]) if row["employer_share"] else Decimal("0"),
            )
            self.assertEqual(
                self._money(grouped["earnings_total"])
                - self._money(grouped["deductions_total"])
                - self._money(grouped["tax_settlement"]),
                self._money(grouped["net"]),
            )

    def test_register_shows_employer_share_on_both_sides_and_in_deductions_total(self):
        """حصة صاحب العمل: عمود استحقاق داخل الإجمالي + أول عمود استقطاع (قرار ٢٨/١٢)."""
        from hr.payslips import payslip_register_payload

        self._bank_employee(code="E002", name="موظف مؤمن")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        row = next(item for item in register["rows"] if item["code"] == "E002")
        share = self._money(row["employer_share"])

        self.assertGreater(share, Decimal("0"))
        # العمود الأول في الاستقطاعات هو حصة صاحب العمل بنفس المبلغ.
        self.assertEqual(register["deduction_columns"][0]["label"], "حصة صاحب العمل")
        self.assertEqual(self._money(row["deduction_cells"][0]), share)
        # وداخلة في إجمالي الاستقطاع، وفي إجمالي الاستحقاق كذلك.
        self.assertGreaterEqual(self._money(row["deductions_total"]), share)
        self.assertEqual(
            self._money(row["earnings_total"]),
            self._money(row["basic"]) + self._money(row["allowances_total"]) + share,
        )
        # وصف الإجماليات = مجموع الصفوف للعمودين.
        self.assertEqual(
            self._money(register["totals"]["deductions"]["GROUP-EMPLOYER-SHARE"]),
            sum((self._money(item["employer_share"]) for item in register["rows"]), Decimal("0")),
        )
        self.assertEqual(
            self._money(register["totals"]["deductions_total"]),
            sum((self._money(item["deductions_total"]) for item in register["rows"]), Decimal("0")),
        )

    def test_register_groups_all_loan_installments_in_one_column(self):
        """قسطان سلفة في شهر واحد = عمود «السلف» واحد بمجموعهما."""
        from hr.payslips import payslip_register_payload

        employee = self._bank_employee(code="E002", name="موظف سلفة")
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-9",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("600"),
            outstanding_balance=Decimal("6000"),
        )
        LoanInstallment.objects.create(loan=loan, due_date=datetime.date(2027, 1, 10), amount=Decimal("500"))
        LoanInstallment.objects.create(loan=loan, due_date=datetime.date(2027, 1, 20), amount=Decimal("700"))
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        loan_lines = [line for line in result.lines.all() if line.code_snapshot.startswith("LOAN-")]
        self.assertEqual(len(loan_lines), 2, [line.code_snapshot for line in loan_lines])

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        loan_columns = [column for column in register["deduction_columns"] if column["label"] == "السلف"]
        self.assertEqual(len(loan_columns), 1, register["deduction_columns"])
        row = next(item for item in register["rows"] if item["code"] == "E002")
        index = register["deduction_columns"].index(loan_columns[0])
        self.assertEqual(self._money(row["deduction_cells"][index]), Decimal("1200.00"))

    def test_register_shows_dash_for_uninsured_employee_employer_share(self):
        """غير المؤمَّن عليه: خلية حصة صاحب العمل فاضية (تظهر «—») مش 0.00."""
        from django.template.loader import render_to_string

        from hr.payslips import payslip_register_payload

        self._bank_employee(code="E002", name="مؤمن")
        uninsured = self._employee(code="E003", basic="8000", insured=False, insurance_wage="0")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        index = register["deduction_columns"].index(
            next(column for column in register["deduction_columns"] if column["label"] == "حصة صاحب العمل")
        )
        by_code = {row["code"]: row for row in register["rows"]}
        self.assertGreater(self._money(by_code["E002"]["employer_share"]), Decimal("0"))
        self.assertEqual(by_code["E003"]["employer_share"], "")
        self.assertEqual(by_code["E003"]["deduction_cells"][index], "")

        html = render_to_string("hr/payslip_register.html", register)
        self.assertIn("—", html)
        self.assertIsNotNone(PayrollResult.objects.get(cycle_id=cycle_id, employee=uninsured))

    def test_register_insurance_wage_is_a_reference_column_outside_every_total(self):
        """الأجر التأميني عمود مرجعي: تُحسب عليه الحصة ولا يدخل أي مجموع."""
        from hr.payslips import payslip_register_payload

        employee = self._employee(code="E004", basic="12000", insurance_wage="9000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)

        insurance = (self.ruleset.configuration or {}).get("insurance") or {}
        rate = Decimal(str(insurance["employee_rate"]))
        minimum = Decimal(str(insurance.get("min_base") or 0))
        maximum = Decimal(str(insurance.get("max_base") or 0)) or Decimal("999999999")

        def _share(wage):
            base = min(max(Decimal(wage), minimum), maximum)
            return (base * rate / Decimal("100")).quantize(Decimal("0.01"))

        expected_share = _share("9000")

        register = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        row = next(item for item in register["rows"] if item["code"] == "E004")

        # العمود يعرض الأجر التأميني المعلن لا الأساسي.
        self.assertEqual(self._money(row["insurance_wage"]), Decimal("9000.00"))
        self.assertEqual(self._money(row["basic"]), Decimal("12000.00"))
        # والحصة المخزنة محسوبة عليه — لا على الأساسي.
        stored = result.lines.filter(code_snapshot="INS-EMP").first()
        self.assertIsNotNone(stored)
        self.assertEqual(Decimal(stored.amount).quantize(Decimal("0.01")), expected_share)
        self.assertLess(expected_share, _share("12000"))
        # ولا يدخل في إجمالي الاستحقاق ولا في صف الإجماليات (مرجعي).
        self.assertEqual(
            self._money(row["earnings_total"]),
            self._money(row["basic"]) + self._money(row["allowances_total"]) + self._money(row["employer_share"]),
        )
        # العمود الأول بقى «الكود» (قرار ٢٨/١٢)، فالأجر التأميني اتزحزح لـindex 3.
        self.assertEqual(register["totals_cells"][3], "")
        # والصف بيقفل بالحرف: إجمالي الاستحقاق − إجمالي الاستقطاع = الصافي،
        # وإجمالي الاستقطاع شامل حصة صاحب العمل (اللي داخلة في الإجمالي).
        self.assertEqual(
            self._money(row["earnings_total"]) - self._money(row["deductions_total"]),
            self._money(row["net"]),
        )


class PayslipPrintTests(HrTestBase):
    def _two_employees(self):
        first = self._employee(code="E001")
        first.full_name_ar = "أحمد محمد"
        first.save(update_fields=["full_name_ar"])
        second = self._employee(code="E002", basic="15000")
        second.full_name_ar = "سارة علي"
        second.bank_account = EG_IBAN
        second.payment_method = "bank"
        second.save(update_fields=["full_name_ar", "bank_account", "payment_method"])
        return first, second

    def test_print_page_has_one_section_per_employee_rtl(self):
        self._two_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/print/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("text/html", resp["Content-Type"])
        html = resp.content.decode()
        self.assertIn('dir="rtl"', html)
        self.assertEqual(html.count('<section class="payslip">'), 2)
        self.assertIn("أحمد محمد", html)
        self.assertIn("سارة علي", html)
        self.assertIn("قسيمة راتب", html)
        self.assertIn(self.company.name, html)
        self.assertIn("صافي المستحق", html)
        self.assertIn("الاستقطاعات", html)
        self.assertIn("window.print()", html)

    def test_print_page_masks_bank_account(self):
        employee = self._employee(code="E001")
        employee.bank_account = EG_IBAN
        employee.payment_method = "bank"
        employee.save(update_fields=["bank_account", "payment_method"])
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        html = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/print/").content.decode()
        self.assertNotIn(EG_IBAN, html)
        self.assertIn(EG_IBAN[-4:], html)

    def test_print_single_employee(self):
        first, _second = self._two_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        html = self.client.get(
            f"/api/hr/payroll-cycles/{cycle_id}/payslips/print/?employee={first.pk}"
        ).content.decode()
        self.assertEqual(html.count('<section class="payslip">'), 1)
        self.assertIn("أحمد محمد", html)
        self.assertNotIn("سارة علي", html)


class BankFileTests(HrTestBase):
    def _mixed_employees(self):
        good = self._employee(code="E001", basic="12000")
        good.payment_method = "bank"
        good.bank_name = "البنك الأهلي المصري"
        good.bank_account = EG_IBAN
        good.full_name_ar = "موظف آيبان صالح"
        good.save(update_fields=["payment_method", "bank_name", "bank_account", "full_name_ar"])
        bad = self._employee(code="E002", basic="9000")
        bad.payment_method = "bank"
        bad.bank_name = "بنك مصر"
        # نفس طول الآيبان المصري (29) بخانتي تحقق خاطئتين — يسقط في mod-97 لا في الطول.
        bad.bank_account = EG_IBAN[:2] + ("99" if EG_IBAN[2:4] != "99" else "98") + EG_IBAN[4:]
        bad.full_name_ar = "موظف آيبان خاطئ"
        bad.save(update_fields=["payment_method", "bank_name", "bank_account", "full_name_ar"])
        cash = self._employee(code="E003", basic="8000")
        cash.payment_method = "cash"
        cash.full_name_ar = "موظف نقدي"
        cash.save(update_fields=["payment_method", "full_name_ar"])
        return good, bad, cash

    def test_bank_file_refused_before_approval(self):
        self._mixed_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معتمدة", str(resp.json()))

    def test_xlsx_has_only_valid_rows_and_review_sheet(self):
        good, bad, cash = self._mixed_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/?file=xlsx")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("spreadsheetml", resp["Content-Type"])
        workbook = load_workbook(io.BytesIO(resp.content))
        self.assertEqual(workbook.sheetnames, ["التحويل البنكي", "مراجعة", "ملخص"])
        rows = list(workbook["التحويل البنكي"].iter_rows(values_only=True))
        self.assertEqual(list(rows[0]), BANK_HEADERS)
        self.assertEqual(len(rows), 2, rows)
        row = rows[1]
        self.assertEqual(row[0], cycle_id)  # رقم الدورة
        self.assertEqual(row[2], "E001")
        self.assertEqual(row[7], EG_IBAN)  # الرقم البنكي كاملًا
        self.assertEqual(row[8], "آيبان صالح")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=good)
        self.assertAlmostEqual(float(row[9]), float(result.net_pay), places=2)
        review = list(workbook["مراجعة"].iter_rows(values_only=True))
        self.assertEqual(len(review), 3)
        reasons = " | ".join(str(item[2]) for item in review[1:])
        self.assertIn("نقدي", reasons)
        self.assertIn("mod-97", reasons)

    def test_csv_has_bom_and_single_row(self):
        good, _bad, _cash = self._mixed_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/?file=csv")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.content.startswith(b"\xef\xbb\xbf"), "CSV بلا BOM لا يفتح عربيًا في Excel")
        text = resp.content.decode("utf-8-sig")
        lines = [line for line in text.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertIn("رقم الدورة", lines[0])
        self.assertIn(str(cycle_id), lines[1])
        self.assertIn("E001", lines[1])
        self.assertNotIn("E002", text)
        # المبلغ بخانتين بلا فرز آلاف: ما يستورده البنك.
        net = f"{Decimal(PayrollResult.objects.get(cycle_id=cycle_id, employee=good).net_pay):.2f}"
        self.assertIn(f",{net},", lines[1])

    def test_unsupported_format_rejected(self):
        self._mixed_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/?file=pdf")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_bank_file_download_is_audited(self):
        self._mixed_employees()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/?file=xlsx")
        entry = AuditLog.objects.filter(resource_type="payroll_cycle", action="export", object_id=cycle_id).first()
        self.assertIsNotNone(entry, "تنزيل الملف البنكي بلا أثر تدقيق")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.details["format"], "xlsx")
        self.assertEqual(entry.details["rows"], 1)


class PayslipScopeAndPermissionTests(HrTestBase):
    def test_branch_user_sees_only_own_branch(self):
        self._employee(code="E001")
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other = Employee.objects.create(
            company=self.company,
            code="E900",
            full_name_ar="موظف فرع آخر",
            branch=other_branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("11000"),
            currency=self.company.currency,
        )
        from hr.services import assign_default_components

        assign_default_components(other)
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        limited = _branch_limited_user(self, "limited", self.branch)
        self.client.force_authenticate(user=limited)
        payload = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/").json()
        codes = [item["employee"]["code"] for item in payload["payslips"]]
        self.assertEqual(codes, ["E001"])
        csv_response = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/bank-file/?file=csv")
        self.assertEqual(csv_response.status_code, 200, csv_response.content)
        text = csv_response.content.decode("utf-8-sig")
        self.assertNotIn("E900", text)
        self.assertNotIn("موظف فرع آخر", text)

    def test_payslips_require_hr_view_permission(self):
        self._employee(code="E001")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        role = Role.objects.create(company=self.company, code="no_hr", name_ar="بلا موارد بشرية")
        user = User.objects.create_user(
            username="no_hr_user", password="x", role=User.Role.HR, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, self.branch)
        self.client.force_authenticate(user=user)
        for url in (
            f"/api/hr/payroll-cycles/{cycle_id}/payslips/",
            f"/api/hr/payroll-cycles/{cycle_id}/payslips/print/",
            f"/api/hr/payroll-cycles/{cycle_id}/bank-file/",
        ):
            self.assertEqual(self.client.get(url).status_code, 403, url)
