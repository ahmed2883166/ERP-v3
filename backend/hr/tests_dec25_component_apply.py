"""تطبيق بند في شهر: مرة واحدة أو مستمر، واستبعاد تلقائي بالسبب.

- «مرة واحدة» يُسند الشهر المختار فقط (من أوله لآخره) فلا يظهر في الشهر
  اللي بعده.
- «مستمر» يُسند من أول الشهر بلا نهاية، فيظهر في الشهور التالية ويُستبعد
  من إعادة التطبيق بنفس السبب.
- المتعارض يُستبعد باسمه وسببه، والباقي يُمضى؛ ولو كلهم مستبعدون يُرفض
  التطبيق كله.
- بند التأمينات/الضريبة لا يُطبَّق يدويًا.
- كل تطبيق يُسجَّل في التدقيق ويُحفظ بلقطة صفوفه للطباعة والتصدير.
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.clock import today as clock_today
from hr.models import ComponentApplication, EmployeeComponent, JobGrade, JobPosition, PayrollComponent
from hr.services import apply_component_application, preview_component_application
from hr.tests import make_company, make_user

PERIOD = (2026, 12)
NEXT = (2027, 1)
# لا تاريخ مستقبلي ثابت: حارس الخزينة يرفض مستندًا ماليًا بتاريخ لم يأت بعد،
# وتاريخ ثابت في ديسمبر صار «المستقبل» في ٢٤/١٢. تاريخ اليوم يمرّ في أي يوم.
PAID_ON = clock_today()


def make_component(
    company,
    code="APP-PCT",
    kind="earning",
    method="percent_basic",
    value="10",
    name="بدل أداء",
    accounts=True,
    payout_mode="payroll",
):
    """بند للتطبيق: بحساباته الافتراضية — البند بلا حساب لا يُطبَّق."""
    from accounting.models import ChartOfAccount

    expense = ChartOfAccount.objects.filter(company=company, code="6200").first() if accounts else None
    payable = ChartOfAccount.objects.filter(company=company, code="2150").first() if accounts else None
    if accounts and (expense is None or payable is None):
        expense = expense or ChartOfAccount.objects.filter(company=company).first()
        payable = payable or ChartOfAccount.objects.filter(company=company).first()
    return PayrollComponent.objects.create(
        company=company,
        code=code,
        name_ar=name,
        kind=kind,
        method=method,
        default_value=Decimal(value),
        is_active=True,
        expense_account=expense,
        payable_account=payable,
        payout_mode=payout_mode,
    )


class ComponentApplyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_apply", "hr", cls.roles)

    def setUp(self):
        from hr.services import assign_default_components

        # قبل أول استخدام: `_employee` بينادي self._assign_defaults، وكان
        # تعريفه بعد الموظفين الثلاثة فتقع كل تستات الملف في setUp.
        self._assign_defaults = assign_default_components
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)
        self.component = make_component(self.company)
        self.first = self._employee("AP-1", "أحمد محمود السيد", "20000")
        self.second = self._employee("AP-2", "منى إبراهيم عبد الله", "12000")
        self.third = self._employee("AP-3", "طارق فتحي حسن", "8000")
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )

    def _employee(self, code, name, basic, **kwargs):
        from hr.models import Employee

        employee = Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=name,
            branch=self.branch,
            hire_date=kwargs.pop("hire_date", datetime.date(2025, 1, 1)),
            basic_salary=Decimal(basic),
            currency=self.company.currency,
            **kwargs,
        )
        self._assign_defaults(employee)
        return employee

    def _preview(self, **kwargs):
        body = dict(component=self.component, year=PERIOD[0], month=PERIOD[1])
        body.update(kwargs)
        return preview_component_application(self.company, **body)

    def _apply(self, **kwargs):
        body = dict(component=self.component, year=PERIOD[0], month=PERIOD[1], actor=self.hr)
        body.update(kwargs)
        return apply_component_application(self.company, **body)

    # 1
    def test_once_applies_only_in_that_month(self):
        application = self._apply(mode=ComponentApplication.Mode.ONCE)

        assignment = EmployeeComponent.objects.get(employee=self.first, component=self.component)
        self.assertEqual(assignment.effective_from, datetime.date(2026, 12, 1))
        self.assertEqual(assignment.effective_to, datetime.date(2026, 12, 31))
        self.assertEqual(application.applied_count, 3)
        # الشهر اللي بعده: مفيش إسناد، فالموظف يظهر تاني في المعاينة.
        next_preview = preview_component_application(
            self.company, component=self.component, year=NEXT[0], month=NEXT[1]
        )
        self.assertEqual(len(next_preview["rows"]), 3)
        self.assertEqual(next_preview["excluded"], [])

    # 2
    def test_recurring_stays_open_and_is_excluded_next_month(self):
        self._apply(mode=ComponentApplication.Mode.RECURRING)

        assignment = EmployeeComponent.objects.get(employee=self.first, component=self.component)
        self.assertIsNone(assignment.effective_to)
        next_preview = preview_component_application(
            self.company, component=self.component, year=NEXT[0], month=NEXT[1]
        )
        self.assertEqual(next_preview["rows"], [])
        self.assertEqual(len(next_preview["excluded"]), 3)
        self.assertIn("له إسناد سارٍ لنفس البند", next_preview["excluded"][0]["reason"])

    # 3
    def test_existing_assignment_is_excluded_by_name_and_reason(self):
        EmployeeComponent.objects.create(
            employee=self.third,
            component=self.component,
            value=None,
            effective_from=datetime.date(2026, 12, 1),
            effective_to=datetime.date(2026, 12, 31),
            is_active=True,
        )

        application = self._apply()

        self.assertEqual(application.applied_count, 2)
        self.assertEqual([item["code"] for item in application.skipped], ["AP-3"])
        self.assertEqual(application.skipped[0]["name"], "طارق فتحي حسن")
        self.assertIn("له إسناد سارٍ لنفس البند", application.skipped[0]["reason"])
        # المتعارض لم يُنشأ له إسناد ثانٍ.
        self.assertEqual(EmployeeComponent.objects.filter(employee=self.third, component=self.component).count(), 1)

    # 4
    def test_system_component_cannot_be_applied_by_hand(self):
        insurance = make_component(self.company, code="SYS-INS-APP", method="employee_insurance", name="تأمينات الموظف")

        with self.assertRaises(ValidationError) as raised:
            apply_component_application(
                self.company, component=insurance, year=PERIOD[0], month=PERIOD[1], actor=self.hr
            )

        self.assertIn("يُسند تلقائيًا", "؛ ".join(raised.exception.messages))
        self.assertFalse(EmployeeComponent.objects.filter(component=insurance).exists())
        self.assertFalse(ComponentApplication.objects.filter(component=insurance).exists())

    # 5
    def test_apply_is_audited_with_counts_and_skipped_names(self):
        EmployeeComponent.objects.create(
            employee=self.third,
            component=self.component,
            value=None,
            effective_from=datetime.date(2026, 12, 1),
            effective_to=datetime.date(2026, 12, 31),
            is_active=True,
        )

        application = self._apply()

        entry = AuditLog.objects.filter(resource_type="component_application", object_id=application.pk).latest("id")
        self.assertEqual(entry.details["applied"], 2)
        self.assertEqual(entry.details["skipped"], 1)
        self.assertEqual(entry.details["skipped_names"], ["AP-3 طارق فتحي حسن"])
        self.assertEqual(entry.details["period"], "2026-12")

    # 6
    def test_all_excluded_refuses_the_whole_application(self):
        for employee in (self.first, self.second, self.third):
            EmployeeComponent.objects.create(
                employee=employee,
                component=self.component,
                value=None,
                effective_from=datetime.date(2026, 12, 1),
                effective_to=datetime.date(2026, 12, 31),
                is_active=True,
            )

        with self.assertRaises(ValidationError) as raised:
            self._apply()

        message = "؛ ".join(raised.exception.messages)
        self.assertIn("كل موظفي النطاق (3)", message)
        self.assertIn("AP-1", message)
        self.assertFalse(ComponentApplication.objects.exists())
        self.assertEqual(EmployeeComponent.objects.filter(component=self.component).count(), 3)

    # 7
    def test_grade_and_contract_type_filters_narrow_the_scope(self):
        grade = JobGrade.objects.create(company=self.company, code="AP-G1", name_ar="الدرجة الأولى")
        position = JobPosition.objects.create(
            company=self.company, code="AP-P1", name_ar="محاسب", department=self.first.department, grade=grade
        )
        self.first.position = position
        self.first.save(update_fields=("position",))
        self.second.contract_type = "fixed"
        self.second.save(update_fields=("contract_type",))

        by_grade = self._preview(grade=grade)
        self.assertEqual([row["code"] for row in by_grade["rows"]], ["AP-1"])

        by_contract = self._preview(contract_type="fixed")
        self.assertEqual([row["code"] for row in by_contract["rows"]], ["AP-2"])

    # 8
    def test_impact_follows_the_component_kind(self):
        earning = self._preview()
        self.assertEqual(earning["rows"][0]["impact"], earning["rows"][0]["amount"])

        deduction = make_component(
            self.company, code="APP-DED", kind="deduction", method="fixed", value="250", name="جزاء"
        )
        preview = preview_component_application(self.company, component=deduction, year=PERIOD[0], month=PERIOD[1])
        self.assertEqual(preview["rows"][0]["amount"], "250.00")
        self.assertEqual(preview["rows"][0]["impact"], "-250.00")

    # 9
    def test_application_snapshot_feeds_print_and_export(self):
        from hr.payslips import component_application_workbook

        application = self._apply()

        self.assertEqual(len(application.rows), 3)
        self.assertEqual(Decimal(application.total_amount), Decimal("4000.00"))
        buf = component_application_workbook(application)
        self.assertGreater(len(buf.getvalue()), 3000)
        skipped_buf = component_application_workbook(application, part="excluded")
        self.assertGreater(len(skipped_buf.getvalue()), 3000)

    # 10
    def test_endpoint_returns_rows_and_counts(self):
        response = self.client.post(
            "/api/hr/employee-components/apply/",
            {
                "component": self.component.pk,
                "year": PERIOD[0],
                "month": PERIOD[1],
                "mode": "once",
                "scope": "all",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["applied_count"], 3)
        self.assertEqual(body["period_label"], "2026-12")
        self.assertEqual(len(body["preview"]["rows"]), 3)

    # 12
    def test_component_without_accounts_cannot_be_applied(self):
        """بند بلا حساب محاسبي يدخل الدورة ولا يجد حسابًا يُرحَّل عليه."""
        bare = make_component(self.company, code="APP-BARE", name="بدل بلا حساب", accounts=False)

        with self.assertRaises(ValidationError) as raised:
            apply_component_application(self.company, component=bare, year=PERIOD[0], month=PERIOD[1], actor=self.hr)

        message = "؛ ".join(raised.exception.messages)
        self.assertIn("بدل بلا حساب", message)
        self.assertIn("حساب المصروف", message)
        self.assertFalse(EmployeeComponent.objects.filter(component=bare).exists())

    # 13
    def test_free_dates_override_the_month(self):
        """«من/إلى تاريخ» يغلبان حدود الشهر: تطبيق من نص الشهر وارد."""
        application = self._apply(
            mode=ComponentApplication.Mode.ONCE,
            from_date="2026-12-16",
            to_date="2026-12-20",
        )

        assignment = EmployeeComponent.objects.get(employee=self.first, component=self.component)
        self.assertEqual(assignment.effective_from, datetime.date(2026, 12, 16))
        self.assertEqual(assignment.effective_to, datetime.date(2026, 12, 20))
        self.assertEqual(application.effective_from, datetime.date(2026, 12, 16))
        self.assertEqual(application.effective_to, datetime.date(2026, 12, 20))

    # 14
    def test_from_date_after_the_month_is_refused_without_end_date(self):
        with self.assertRaises(ValidationError) as raised:
            self._apply(from_date="2027-02-10")

        self.assertIn("بعد آخر يوم في الشهر", "؛ ".join(raised.exception.messages))
        self.assertFalse(ComponentApplication.objects.exists())

    # 15
    def test_separate_sheet_creates_no_assignment_and_no_payroll_line(self):
        """الكشف المنفصل لا يُسند ولا يدخل دورة المرتبات ولا تأميناتها."""
        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة.
        self._month_cycle()
        separate = make_component(
            self.company, code="APP-SEP", name="حافز منفصل", method="fixed", value="1000", payout_mode="separate"
        )

        application = apply_component_application(
            self.company, component=separate, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )

        self.assertEqual(application.payout_mode, "separate")
        self.assertEqual(application.status, "applied")
        self.assertEqual(application.applied_count, 3)
        # لا إسناد: المحرك لا يراه أصلًا.
        self.assertFalse(EmployeeComponent.objects.filter(component=separate).exists())
        self._month_cycle(period=NEXT)
        self.assertEqual(
            preview_component_application(self.company, component=separate, year=NEXT[0], month=NEXT[1])["excluded"], []
        )

    # 16
    def test_separate_sheet_payment_posts_expense_against_treasury(self):
        from accounting.models import JournalLine
        from accounting.services import get_account
        from treasury.models import TreasuryTransaction

        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة.
        self._month_cycle()
        separate = make_component(
            self.company, code="APP-SEP2", name="حافز منفصل ٢", method="fixed", value="1000", payout_mode="separate"
        )
        application = apply_component_application(
            self.company, component=separate, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        self.cash.refresh_from_db()
        before = self.cash.current_balance
        from hr.services import approve_component_application, pay_component_application

        # الاعتماد أولًا: الاستحقاق يُثبت في الدفاتر قبل خروج النقد.
        approve_component_application(application.pk, actor=self.hr)
        paid = pay_component_application(
            application.pk, treasury_account=self.cash, actor=self.hr, payment_date=PAID_ON
        )

        self.assertEqual(paid.status, "paid")
        transaction = TreasuryTransaction.objects.get(pk=paid.payment_transaction_id)
        self.assertEqual(transaction.kind, TreasuryTransaction.Kind.PAYMENT)
        # الخزينة تدفع الصافي وحده (٣٠٠٠ إجمالي − ٦٠٠ ضريبة كشف)، والضريبة
        # التزام على 2110 — البنك مش بيدفع الضريبة للموظف.
        self.assertEqual(Decimal(paid.total_amount), Decimal("3000.00"))
        self.assertEqual(Decimal(paid.tax_amount), Decimal("600.00"))
        self.assertEqual(Decimal(paid.net_amount), Decimal("2400.00"))
        self.assertEqual(transaction.amount, Decimal(paid.net_amount))
        # الصرف يقفل **التزام البند** لا المصروف: المصروف اتسجل عند الاعتماد.
        self.assertEqual(transaction.counterpart_account_id, separate.payable_account_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before - Decimal(paid.net_amount))
        # الضريبة سُجلت عند الاعتماد (قيد الاستحقاق) لا عند الصرف.
        tax_credit = JournalLine.objects.filter(
            entry=paid.accrual_journal, account=get_account(self.company, "2110")
        ).aggregate(total=Sum("credit"))["total"]
        self.assertEqual(tax_credit, Decimal(paid.tax_amount))
        self.assertIsNone(paid.tax_journal)
        # لا إسناد حتى بعد الصرف: الصرف لم يقرّب الكشف من المرتب.
        self.assertFalse(EmployeeComponent.objects.filter(component=separate).exists())

    # 17
    def test_separate_sheet_payment_can_be_reversed(self):
        from hr.services import cancel_component_application_payment, pay_component_application

        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة.
        self._month_cycle()
        separate = make_component(
            self.company, code="APP-SEP3", name="حافز منفصل ٣", method="fixed", value="500", payout_mode="separate"
        )
        application = apply_component_application(
            self.company, component=separate, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        self.cash.refresh_from_db()
        before = self.cash.current_balance
        from hr.services import approve_component_application

        approve_component_application(application.pk, actor=self.hr)
        pay_component_application(application.pk, treasury_account=self.cash, actor=self.hr, payment_date=PAID_ON)

        reverted = cancel_component_application_payment(application.pk, actor=self.hr)

        # عكس الصرف يرجّع «معتمد»: قيد الاستحقاق ما زال قائمًا والالتزام لم يسقط.
        self.assertEqual(reverted.status, "approved")
        self.assertIsNotNone(reverted.payment_reversal_transaction_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, before)
        # ولا يُعكس مرتين.
        with self.assertRaises(ValidationError):
            cancel_component_application_payment(application.pk, actor=self.hr)

    # 18
    def test_payroll_component_cannot_be_paid_as_a_sheet(self):
        from hr.services import pay_component_application

        application = self._apply()

        with self.assertRaises(ValidationError) as raised:
            pay_component_application(application.pk, treasury_account=self.cash, actor=self.hr)

        self.assertIn("مع دورة المرتبات", "؛ ".join(raised.exception.messages))

    # 19
    def test_separate_sheet_cannot_be_paid_twice(self):
        from hr.services import pay_component_application

        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة.
        self._month_cycle()
        separate = make_component(
            self.company, code="APP-SEP4", name="حافز منفصل ٤", method="fixed", value="100", payout_mode="separate"
        )
        application = apply_component_application(
            self.company, component=separate, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        from hr.services import approve_component_application

        approve_component_application(application.pk, actor=self.hr)
        pay_component_application(application.pk, treasury_account=self.cash, actor=self.hr, payment_date=PAID_ON)

        with self.assertRaises(ValidationError) as raised:
            pay_component_application(application.pk, treasury_account=self.cash, actor=self.hr, payment_date=PAID_ON)

        self.assertIn("مصروف من قبل", "؛ ".join(raised.exception.messages))

    # 20
    def test_separate_sheet_excludes_employees_already_on_a_previous_sheet(self):
        # وعاء ضريبة الكشف يُقرأ من دورة الشهر نفسها، فلا تطبيق بلا دورة.
        self._month_cycle()
        separate = make_component(
            self.company, code="APP-SEP5", name="حافز منفصل ٥", method="fixed", value="200", payout_mode="separate"
        )
        apply_component_application(self.company, component=separate, year=PERIOD[0], month=PERIOD[1], actor=self.hr)

        second = preview_component_application(self.company, component=separate, year=PERIOD[0], month=PERIOD[1])

        self.assertEqual(second["rows"], [])
        self.assertEqual(len(second["excluded"]), 3)
        self.assertIn("كشف منفصل لنفس البند", second["excluded"][0]["reason"])

    # --- ضريبة الكشف المنفصل: طريقة دفع لا إعفاء (قرار أحمد ٢٤/١٢/٢٠٢٦) ---

    def _month_cycle(self, taxable_base="10000", period=PERIOD):
        """دورة مرتبات للشهر تحمل وعاءً ضريبيًا معروفًا — مصدر وعاء الكشف."""
        from hr.models import PayrollCycle, PayrollResult, PayrollResultLine

        start = datetime.date(period[0], period[1], 1)
        end = datetime.date(period[0], period[1], calendar.monthrange(period[0], period[1])[1])
        cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=start,
            period_end=end,
            payment_date=end,
            status=PayrollCycle.Status.CALCULATED,
        )
        for employee in (self.first, self.second, self.third):
            result = PayrollResult.objects.create(
                cycle=cycle,
                employee=employee,
                branch=self.branch,
                basic_salary_snapshot=employee.basic_salary,
                earnings_total=employee.basic_salary,
                employee_deductions_total=Decimal("0"),
                employer_share_total=Decimal("0"),
                net_pay=employee.basic_salary,
                company_cost=employee.basic_salary,
            )
            PayrollResultLine.objects.create(
                result=result,
                code_snapshot="TAX",
                name_snapshot="ضريبة كسب العمل",
                kind_snapshot="deduction",
                amount=Decimal("0"),
                calculation_snapshot={"method": "progressive_tax", "taxable_base": taxable_base},
            )
        return cycle

    def _separate_component(self, code="APP-TAX", value="1000", taxable=True, reference=""):
        component = make_component(
            self.company, code=code, name="حافز منفصل", method="fixed", value=value, payout_mode="separate"
        )
        component.affects_taxable_base = taxable
        component.tax_exemption_reference = reference
        component.save(update_fields=("affects_taxable_base", "tax_exemption_reference"))
        return component

    # 22
    def test_separate_sheet_tax_uses_the_cycle_tax_engine(self):
        """ضريبة الكشف = فرق سنوي بنفس دالة الدورة (bonus_marginal_tax)."""
        from hr.services import bonus_marginal_tax, resolve_tax_config

        self._month_cycle(taxable_base="10000")
        component = self._separate_component()

        preview = preview_component_application(self.company, component=component, year=PERIOD[0], month=PERIOD[1])

        period_end = datetime.date(PERIOD[0], PERIOD[1], 31)
        expected = bonus_marginal_tax(
            Decimal("10000"),
            Decimal("0"),
            Decimal("1000"),
            {"tax": resolve_tax_config(self.company.country, period_end, company=self.company)},
        )
        self.assertGreater(expected, Decimal("0"))
        self.assertEqual(Decimal(preview["rows"][0]["tax"]), expected)
        self.assertEqual(
            Decimal(preview["rows"][0]["net"]),
            Decimal(preview["rows"][0]["amount"]) - expected,
        )
        # الإجمالي والضريبة والصافي على مستوى الكشف.
        self.assertEqual(Decimal(preview["totals"]["tax"]), expected * 3)
        self.assertEqual(
            Decimal(preview["totals"]["net"]),
            Decimal(preview["totals"]["amount"]) - Decimal(preview["totals"]["tax"]),
        )

    # 23
    def test_sheet_tax_and_net_are_saved_with_the_application(self):
        self._month_cycle()
        component = self._separate_component(code="APP-TAX2")

        application = apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )

        self.assertGreater(Decimal(application.tax_amount), Decimal("0"))
        self.assertEqual(
            Decimal(application.net_amount),
            Decimal(application.total_amount) - Decimal(application.tax_amount),
        )
        self.assertEqual(
            Decimal(application.tax_amount),
            sum(Decimal(row["tax"]) for row in application.rows),
        )

    # 24
    def test_separate_sheet_needs_the_month_cycle_for_its_base(self):
        """بلا دورة للشهر لا يوجد وعاء — الكشف يُرفض بدل اختراع وعاء."""
        component = self._separate_component(code="APP-TAX3")

        with self.assertRaises(ValidationError) as raised:
            apply_component_application(
                self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
            )

        self.assertIn("دورة مرتبات محسوبة", "؛ ".join(raised.exception.messages))
        self.assertFalse(ComponentApplication.objects.filter(component=component).exists())

    # 25
    def test_exemption_without_a_reference_is_refused(self):
        """إعفاء بلا سند مرفوض — في السيريالايزر وفي الموديل."""
        from hr.serializers import PayrollComponentSerializer

        serializer = PayrollComponentSerializer(
            data={
                "code": "APP-EXEMPT",
                "name_ar": "بدل معفى",
                "kind": "earning",
                "method": "fixed",
                "default_value": "500",
                "affects_taxable_base": False,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("tax_exemption_reference", serializer.errors)

        component = make_component(self.company, code="APP-EXEMPT2", name="بدل معفى ٢")
        component.affects_taxable_base = False
        component.tax_exemption_reference = ""
        with self.assertRaises(ValidationError) as raised:
            component.full_clean()
        self.assertIn("tax_exemption_reference", raised.exception.message_dict)

    # 26
    def test_exempt_component_with_reference_has_no_sheet_tax(self):
        self._month_cycle()
        component = self._separate_component(code="APP-EXEMPT3", taxable=False, reference="م ١٣ — بدل انتقال بمستندات")

        preview = preview_component_application(self.company, component=component, year=PERIOD[0], month=PERIOD[1])

        self.assertEqual(Decimal(preview["totals"]["tax"]), Decimal("0"))
        self.assertEqual(Decimal(preview["totals"]["net"]), Decimal(preview["totals"]["amount"]))
        self.assertEqual(Decimal(preview["rows"][0]["taxable"]), Decimal("0"))

    # 27
    def test_payment_pays_the_net_and_posts_the_tax_to_2110(self):
        from accounting.models import JournalLine
        from accounting.services import get_account
        from hr.services import pay_component_application

        self._month_cycle()
        component = self._separate_component(code="APP-TAX4")
        application = apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        before = self.cash.current_balance
        from hr.services import approve_component_application

        # الاعتماد أولًا: الاستحقاق (مصروف/التزام) يُثبت قبل خروج النقد.
        approve_component_application(application.pk, actor=self.hr)
        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
        )

        self.cash.refresh_from_db()
        self.assertEqual(paid.status, "paid")
        # الخزينة تدفع الصافي فقط.
        self.assertEqual(before - self.cash.current_balance, Decimal(paid.net_amount))
        self.assertEqual(Decimal(paid.payment_transaction.amount), Decimal(paid.net_amount))
        # الضريبة التزام على 2110 بمبلغ الضريبة — تُقيَّد عند الاعتماد.
        self.assertIsNotNone(paid.accrual_journal_id)
        tax_credit = JournalLine.objects.filter(
            entry=paid.accrual_journal, account=get_account(self.company, "2110")
        ).aggregate(total=Sum("credit"))["total"]
        self.assertEqual(tax_credit, Decimal(paid.tax_amount))
        # المصروف على حساب البند = الإجمالي، مرة واحدة وعند الاعتماد.
        expense_debit = JournalLine.objects.filter(
            entry__company=self.company,
            account=component.expense_account,
            entry__source_type="component_application",
            entry__status="POSTED",
        ).aggregate(total=Sum("debit"))["total"]
        self.assertEqual(expense_debit, Decimal(paid.total_amount))

    # 28
    def test_reversing_the_payment_reverses_the_tax_journal(self):
        from accounting.models import JournalLine
        from accounting.services import get_account
        from hr.services import cancel_component_application_payment, pay_component_application

        self._month_cycle()
        component = self._separate_component(code="APP-TAX5")
        application = apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        from hr.services import approve_component_application, cancel_component_application_approval

        approve_component_application(application.pk, actor=self.hr)
        paid = pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
        )

        reversed_sheet = cancel_component_application_payment(paid.pk, actor=self.hr)

        # عكس الصرف يرجّع الكشف «معتمد»: الاستحقاق ما زال قائمًا.
        self.assertEqual(reversed_sheet.status, "approved")
        self.assertIsNone(reversed_sheet.paid_at)
        # والالتزام الضريبي يفضل على 2110 بمبلغ الضريبة (ما اتلغاش بعكس النقد).
        net_credit = JournalLine.objects.filter(
            entry__company=self.company,
            account=get_account(self.company, "2110"),
            entry__status__in=("POSTED", "REVERSED"),
        ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
        self.assertEqual(
            (net_credit["credit"] or Decimal("0")) - (net_credit["debit"] or Decimal("0")),
            Decimal(paid.tax_amount),
        )
        # وإلغاء الاعتماد هو اللى يشيل الالتزام: صافي 2110 = صفر.
        cancel_component_application_approval(paid.pk, actor=self.hr)
        net_credit = JournalLine.objects.filter(
            entry__company=self.company,
            account=get_account(self.company, "2110"),
            entry__status__in=("POSTED", "REVERSED"),
        ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
        self.assertEqual(
            (net_credit["credit"] or Decimal("0")) - (net_credit["debit"] or Decimal("0")),
            Decimal("0"),
        )

    # 30
    def test_tax_exempt_review_lists_legacy_exempt_components(self):
        """صفوف قديمة معفاة بلا سند تظهر للعين — مفيش backfill، فالتحذير هو الحماية."""
        legacy = make_component(self.company, code="APP-LEGACY", name="بدل قديم معفى")
        # صف قديم سبق الإصلاح: يُكتب بـupdate عشان يتجاوز حارس save().
        PayrollComponent.objects.filter(pk=legacy.pk).update(affects_taxable_base=False)
        documented = make_component(self.company, code="APP-DOC", name="بدل معفى بسند")
        PayrollComponent.objects.filter(pk=documented.pk).update(
            affects_taxable_base=False,
            tax_exemption_reference="م ١٣ — بدل انتقال بمستندات",
        )
        make_component(self.company, code="APP-TAXED", name="بدل خاضع")

        response = self.client.get("/api/hr/payroll-components/tax-exempt-review/")

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        codes = [item["code"] for item in body["components"]]
        self.assertIn("APP-LEGACY", codes)
        self.assertNotIn("APP-DOC", codes)
        self.assertNotIn("APP-TAXED", codes)
        self.assertEqual(body["count"], len(codes))

    # 29
    def test_tax_report_shows_the_separate_sheet(self):
        """الإقرار الشهري يقرأ الدورات وحدها؛ الكشف المنفصل له مسار فيه."""
        from hr.services import pay_component_application
        from reports.services import payroll_tax

        self._month_cycle()
        component = self._separate_component(code="APP-TAX6")
        application = apply_component_application(
            self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
        )
        from hr.services import approve_component_application

        approve_component_application(application.pk, actor=self.hr)
        pay_component_application(
            application.pk,
            treasury_account=self.cash,
            actor=self.hr,
            payment_date=PAID_ON,
        )

        report = payroll_tax(
            self.company, datetime.date(PERIOD[0], PERIOD[1], 1), datetime.date(PERIOD[0], PERIOD[1], 31)
        )

        sheet_rows = [row for row in report["rows"] if row.get("source") == "component_sheet"]
        self.assertEqual(len(sheet_rows), 3)
        self.assertTrue(all(row["posted"] for row in sheet_rows))
        self.assertEqual(sum(Decimal(row["tax"]) for row in sheet_rows), Decimal(application.tax_amount))

    # 21
    def test_saved_sheet_total_equals_the_preview_total(self):
        """إجمالي الكشف المحفوظ = إجمالي المعاينة بنفس الفلتر والشهر.

        الكشف هو اللي بيتصرف منه فلوس، فلو اتحسب بطريقة تانية غير اللي
        المستخدم شافها في المعاينة، الصرف يطلع برقم غير المعتمد.
        """
        # ضريبة الكشف المنفصل تُقرأ من دورة الشهر، فلا معاينة بلا دورة.
        self._month_cycle()
        for payout_mode, method, value in (("payroll", "percent_basic", "10"), ("separate", "fixed", "1000")):
            with self.subTest(payout_mode=payout_mode):
                component = make_component(
                    self.company,
                    code=f"APP-SUM-{payout_mode[:3].upper()}",
                    name=f"بند مجموع {payout_mode}",
                    method=method,
                    value=value,
                    payout_mode=payout_mode,
                )
                preview = preview_component_application(
                    self.company, component=component, year=PERIOD[0], month=PERIOD[1]
                )
                application = apply_component_application(
                    self.company, component=component, year=PERIOD[0], month=PERIOD[1], actor=self.hr
                )

                self.assertEqual(Decimal(application.total_amount), Decimal(preview["totals"]["amount"]))
                self.assertEqual(application.applied_count, preview["totals"]["count"])
                self.assertEqual(application.applied_count, len(preview["rows"]))
                self.assertEqual(application.rows, preview["rows"])
                self.assertEqual(
                    sum(Decimal(row["amount"]) for row in application.rows),
                    Decimal(application.total_amount),
                )
                self.assertEqual(
                    sum(Decimal(row["amount"]) for row in application.rows),
                    Decimal(preview["totals"]["amount"]),
                )

    # 11
    def test_apply_preview_endpoint_writes_nothing(self):
        response = self.client.post(
            "/api/hr/employee-components/apply-preview/",
            {
                "component": self.component.pk,
                "year": PERIOD[0],
                "month": PERIOD[1],
                "scope": "all",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["totals"]["count"], 3)
        self.assertFalse(ComponentApplication.objects.exists())
        self.assertFalse(EmployeeComponent.objects.filter(component=self.component).exists())

    # تكرار الموظف في القائمة: الشاشة قد ترسل نفس الموظف مرتين (اختيار
    # مكرر أو لصق قائمة). التطبيق يُنشئ إسنادًا واحدًا فيُحتسب البند مرة.
    def test_duplicate_employee_in_list_creates_one_assignment(self):
        application = self._apply(
            mode=ComponentApplication.Mode.ONCE,
            scope=ComponentApplication.Scope.LIST,
            listed=[self.first, self.first, self.first],
        )
        self.assertEqual(
            EmployeeComponent.objects.filter(employee=self.first, component=self.component).count(),
            1,
        )
        self.assertEqual(application.applied_count, 1)

    def test_duplicate_employee_in_preview_is_counted_once(self):
        preview = self._preview(
            scope=ComponentApplication.Scope.LIST,
            listed=[self.first, self.first],
        )
        self.assertEqual([row["employee"] for row in preview["rows"]], [self.first.pk])
