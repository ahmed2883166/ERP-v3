"""أعمار ذمم المرضى وشركات التأمين (2026-12-13).

كانت ذمم القطاع الطبي غير ظاهرة في أي تقرير: فاتورة الزيارة ترحّل حصة
المريض على 1100 وحصة التأمين على 1120، وأعمار ذمم العملاء تقرأ فواتير
البيع فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from medical.models import Patient, Visit
from medical.services import create_visit_invoice, post_visit_invoice, submit_insurance_claim
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from reports.services import medical_receivables_aging


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((l.debit for l in lines), Decimal("0")) - sum((l.credit for l in lines), Decimal("0"))


class MedicalReceivablesAgingTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(
            name="عيادة", currency_code="EGP", country="EG", prevent_self_approval=False
        )
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="med-user", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        create_fiscal_year(company, 2026)
        self.company = company
        self.branch = branch
        self.doctor = Employee.objects.create(
            company=company,
            branch=branch,
            code="D1",
            full_name_ar="دكتور",
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=company.currency,
        )
        self.patient = Patient.objects.create(
            company=company, name="مريض", insurance_company="شركة تأمين", insurance_coverage_pct=Decimal("80")
        )

    def _posted_invoice(self, visit_date, fee="500"):
        visit = Visit.objects.create(
            company=self.company, branch=self.branch, patient=self.patient, doctor=self.doctor, visit_date=visit_date
        )
        invoice = create_visit_invoice(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=visit_date,
            examination_fee=Decimal(fee),
            user=self.user,
        )
        post_visit_invoice(invoice.pk, company=self.company, actor=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_report_ties_to_ledger_and_buckets(self):
        self._posted_invoice(datetime.date(2026, 2, 3))
        report = medical_receivables_aging(self.company, datetime.date(2026, 12, 31))
        # 500 بغطية 80% = 400 تأمين + 100 مريض.
        self.assertEqual(Decimal(report["patient_total"]), Decimal("100.00"))
        self.assertEqual(Decimal(report["insurance_total"]), Decimal("400.00"))
        self.assertEqual(Decimal(report["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(report["patient_total"]), gl_balance(self.company, "1100"))
        self.assertEqual(Decimal(report["insurance_total"]), gl_balance(self.company, "1120"))
        self.assertEqual(report["patients"][0]["partner_name"], "مريض")
        self.assertEqual(report["insurers"][0]["partner_name"], "شركة تأمين")
        self.assertEqual(Decimal(report["buckets"]["over_90"]), Decimal("500.00"))

    def test_invoice_after_as_of_is_excluded(self):
        self._posted_invoice(datetime.date(2026, 6, 1))
        report = medical_receivables_aging(self.company, datetime.date(2026, 5, 31))
        self.assertEqual(Decimal(report["total"]), Decimal("0.00"))
        self.assertEqual(report["patients"], [])

    def test_insurance_ages_from_claim_submission_not_invoice_date(self):
        """M-086: ذمة شركة التأمين تبدأ من تقديم المطالبة لا من تاريخ الفاتورة."""
        invoice = self._posted_invoice(datetime.date(2026, 2, 3))
        submit_insurance_claim(
            invoice.pk, company=self.company, actor=self.user, submitted_date=datetime.date(2026, 12, 1)
        )
        report = medical_receivables_aging(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(report["buckets"]["1_30"]), Decimal("400.00"))
        self.assertEqual(Decimal(report["pending_claims"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["insurers"][0]["overdue"]), Decimal("400.00"))
        self.assertEqual(Decimal(report["buckets"]["over_90"]), Decimal("100.00"))
        self.assertEqual(Decimal(report["insurance_total"]), gl_balance(self.company, "1120"))

    def test_unclaimed_insurance_is_not_overdue_but_stays_in_aging(self):
        """M-086: مطالبة لم تُقدَّم ليست متأخرة، لكنها تبقى في 1120 وفي الأعمار."""
        self._posted_invoice(datetime.date(2026, 2, 3))
        report = medical_receivables_aging(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(report["pending_claims"]), Decimal("400.00"))
        self.assertEqual(Decimal(report["insurers"][0]["overdue"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["buckets"]["over_90"]), Decimal("500.00"))
        self.assertEqual(Decimal(report["insurance_total"]), gl_balance(self.company, "1120"))
