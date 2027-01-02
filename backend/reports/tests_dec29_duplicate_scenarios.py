"""تكرار المستند/الدورة في التقارير المالية: يُحسب مرتين إذا كان مستندين فعلًا.

قاعدة أحمد (٢٩/١٢): كل تقرير مالي يُراجَع بسيناريو تكرار قبل التسليم — نفس
المستند مرتين، ودورتان بنفس العنوان. القاعدة هنا: التقرير **لا يدمج ولا
يحذف** صفًا لأن مرجعه متكرر؛ كل مستند مرحّل يُحسب مرة واحدة بعدد مستنداته،
والميزان يفضل متوازنًا. الخطر المقابل (احتساب نفس الصف مرتين بالخطأ) محروس
باختبارات المصدر الواحد لكل تقرير.
"""

import datetime
from decimal import Decimal

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from accounting.services import get_account
from django.test import TestCase
from hr.models import BonusLine, BonusRun, Employee, PayrollComponent
from purchasing.tests import make_company
from reports.services import balance_sheet, bonus_signature_sheet, income_statement


class SameDocumentTwiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()

    def _post(self, revenue, amount, reference):
        cash = get_account(self.company, "1000")
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="مستند مكرر",
            source_type="manual",
            source_id=reference,
            lines=[
                {"account": cash, "debit": amount, "credit": 0},
                {"account": revenue, "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_income_statement_counts_two_documents_with_the_same_reference(self):
        """تكرار المرجع: مستندان فعلًا بنفس المرجع يُحسبان مرتين لا مرة."""
        revenue = ChartOfAccount.objects.create(
            company=self.company, code="4988", name_ar="إيراد متكرر", kind=ChartOfAccount.Kind.REVENUE
        )
        for _ in range(2):
            self._post(revenue, Decimal("700"), "REF-DUP-1")
        result = income_statement(self.company, self.today, self.today)
        # مستندان فعلًا بنفس المرجع: ٧٠٠ + ٧٠٠، لا ٧٠٠ ولا ٢١٠٠.
        self.assertEqual(Decimal(result["revenue"]), Decimal("1400.00"))

    def test_balance_sheet_stays_balanced_with_a_repeated_document(self):
        """تكرار المستند: الميزانية تفضل متوازنة بعد مستند مكرر المرجع."""
        revenue = ChartOfAccount.objects.create(
            company=self.company, code="4989", name_ar="إيراد متكرر ٢", kind=ChartOfAccount.Kind.REVENUE
        )
        for _ in range(2):
            self._post(revenue, Decimal("500"), "REF-DUP-2")
        sheet = balance_sheet(self.company, self.today)
        assets = Decimal(str(sheet["assets"]).replace(",", ""))
        liabilities = Decimal(str(sheet["liabilities"]).replace(",", ""))
        total_equity = Decimal(str(sheet["total_equity"]).replace(",", ""))
        self.assertTrue(sheet["balanced"])
        self.assertEqual(assets, liabilities + total_equity)
        # المستندان المكرران ظاهران في الأصل: ٥٠٠ + ٥٠٠.
        self.assertGreaterEqual(assets, Decimal("1000.00"))


class DuplicateBonusRunSheetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def _employee(self, code):
        return Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar=f"موظف {code}",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
        )

    def _run(self, title, amount):
        component = PayrollComponent.objects.filter(company=self.company, code="BONUS").first()
        if component is None:
            component = PayrollComponent.objects.create(
                company=self.company,
                code="BONUS",
                name_ar="مكافأة",
                kind="earning",
                method="fixed",
                default_value=Decimal("0"),
                base="fixed",
                is_recurring=False,
            )
        run = BonusRun.objects.create(
            company=self.company,
            title=title,
            component=component,
            calculation=BonusRun.Calculation.FIXED,
            status=BonusRun.Status.APPROVED,
        )
        employee = self._employee(f"B{run.pk}")
        BonusLine.objects.create(run=run, employee=employee, amount=Decimal(amount))
        return run, employee

    def test_two_runs_with_the_same_title_keep_their_own_rows(self):
        """تكرار الدورة: دورتان بنفس العنوان تحتفظ كل واحدة بصفوفها."""
        first, first_employee = self._run("مكافأة ديسمبر", "1000")
        second, second_employee = self._run("مكافأة ديسمبر", "250")
        first_sheet = bonus_signature_sheet(self.company, run_id=first.pk)
        second_sheet = bonus_signature_sheet(self.company, run_id=second.pk)
        self.assertEqual([row["employee_name"] for row in first_sheet["rows"]], [first_employee.full_name_ar])
        self.assertEqual([row["employee_name"] for row in second_sheet["rows"]], [second_employee.full_name_ar])
        self.assertEqual(Decimal(first_sheet["totals"]["amount"].replace(",", "")), Decimal("1000.00"))
        self.assertEqual(Decimal(second_sheet["totals"]["amount"].replace(",", "")), Decimal("250.00"))
