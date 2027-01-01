"""كشف حساب مريض وربحية كل المشاريع — أرقام على مستندات مرحّلة فعلية.

كشف المريض: فاتورة زيارة 500 بغطاء تأمين 80% ⇒ حصة المريض 100، ثم تحصيل
40. كشف فترة فبراير: رصيد افتتاحي 100 (فاتورة يناير) + 100 فاتورة فبراير
− 40 تحصيل = 160، ويطابق أعمار ذمم المرضى في 28 فبراير.

ربحية المشاريع: مشروع بفاتورة مستخلص 50 × 1,000 = 50,000 معتمدة، وصرف
مواد 12 وحدة (10 × 50 + 2 × 70 = 640) ⇒ مجمل ربح 49,360، ومشروع بلا
مستندات أصفاره. كل صف يطابق تقرير تكلفة المشروع نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from medical.models import Patient, Visit, VisitPayment
from medical.services import collect_visit_payment, create_visit_invoice, post_visit_invoice
from modules.services import activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from reports.export_specs import REPORT_SPECS
from reports.services import medical_receivables_aging, patient_statement, project_profitability_report
from retail.costing import receive_stock
from retail.models import Product
from treasury.models import TreasuryAccount

D = Decimal


def _medical_company():
    company = create_company_with_setup(
        name="عيادة كشف", currency_code="EGP", country="EG", prevent_self_approval=False
    )
    # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="med-stmt-user", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2026)
    return company, branch, user


class PatientStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = _medical_company()
        self.doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="D1",
            full_name_ar="دكتور",
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self.patient = Patient.objects.create(
            company=self.company, name="مريض كشف", insurance_company="تأمين", insurance_coverage_pct=Decimal("80")
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق العيادة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        self.january = self._invoice(datetime.date(2026, 1, 10))
        self.february = self._invoice(datetime.date(2026, 2, 10))
        collect_visit_payment(
            company=self.company,
            branch=self.branch,
            invoice=self.february,
            treasury_account=self.cash,
            payment_date=datetime.date(2026, 2, 15),
            amount=Decimal("40"),
            kind=VisitPayment.Kind.PATIENT,
            user=self.user,
        )

    def _invoice(self, on_date):
        visit = Visit.objects.create(
            company=self.company, branch=self.branch, patient=self.patient, doctor=self.doctor, visit_date=on_date
        )
        invoice = create_visit_invoice(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=on_date,
            examination_fee=Decimal("500"),
            user=self.user,
        )
        post_visit_invoice(invoice.pk, company=self.company, actor=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_statement_charges_only_the_patient_share(self):
        report = patient_statement(self.company, self.patient, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        # حصة المريض 100 من كل فاتورة (500 − 80% تأمين)، والتأمين عمود للعلم.
        self.assertEqual(report["total_charged"], "100.00")
        self.assertEqual(report["total_paid"], "40.00")
        self.assertEqual(report["insurance_share_total"], "400.00")
        self.assertEqual(report["visit_count"], 1)

    def test_opening_and_closing_balances(self):
        report = patient_statement(self.company, self.patient, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        # فاتورة يناير 100 قبل بداية الفترة = رصيد افتتاحي.
        self.assertEqual(report["opening_balance"], "100.00")
        self.assertEqual(report["closing_balance"], "160.00")
        # الرصيد الجاري في آخر سطر = الرصيد الختامي.
        self.assertEqual(report["rows"][-1]["balance"], "160.00")

    def test_statement_ties_to_medical_aging(self):
        report = patient_statement(self.company, self.patient, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        aging = medical_receivables_aging(self.company, datetime.date(2026, 2, 28))
        self.assertEqual(report["reconciliation"]["aging_due"], aging["patient_total"])
        self.assertEqual(report["reconciliation"]["difference"], "0.00")


class ProjectProfitabilityTests(TestCase):
    def setUp(self):
        from contracting.tests import make_approver, make_company

        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())
        self.customer = create_customer_with_opening(company=self.company, name="عميل مشروع", opening_balance=0)
        self.project_id = self._project("برج الربحية", "80000")
        self.empty_project_id = self._project("مشروع بلا مستندات", "0")
        self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "title": "عقد",
                "amount": "100000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        )
        boq = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project_id,
                "code": "B1",
                "description": "خرسانة",
                "unit": "م3",
                "quantity": "100",
                "unit_price": "1000",
            },
            format="json",
        )
        self.assertEqual(boq.status_code, 201, boq.content)
        self.boq_id = boq.data["id"]
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM-PROF",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=10, unit_cost=Decimal("50")
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=10, unit_cost=Decimal("70")
        )
        billing = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "billing_date": self.today,
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq_id, "executed_quantity": "50", "unit_price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(billing.status_code, 201, billing.content)
        self.client.force_authenticate(user=self.approver)
        approved = self.client.post(f"/api/contracting/billings/{billing.data['id']}/approve/", {}, format="json")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.client.force_authenticate(user=self.user)
        issue = self.client.post(
            "/api/contracting/material-issues/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "product": self.product.pk,
                "quantity": "12",
                "issue_date": self.today,
            },
            format="json",
        )
        self.assertEqual(issue.status_code, 201, issue.content)
        posted = self.client.post(f"/api/contracting/material-issues/{issue.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)

    def _project(self, name, budget):
        project = self.client.post(
            "/api/contracting/projects/",
            {"name": name, "client": self.customer.pk, "budget": budget, "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(project.status_code, 201, project.content)
        return project.data["id"]

    def test_portfolio_rows_match_the_project_cost_report(self):
        from contracting.models import Project
        from contracting.services import project_cost_report

        report = project_profitability_report(self.company)
        rows = {row["project_id"]: row for row in report["rows"]}
        project = Project.objects.get(pk=self.project_id)
        single = project_cost_report(project)
        # رقم واحد في مكانين: التقرير المجمّع لا يحسب شيئًا من عنده.
        # التقرير المجمّع يعرض نصوصًا مالية منسقة، وتقرير التكلفة يُرجع
        # Decimal — المقارنة بالقيمة لا بنوع الحقل.
        self.assertEqual(Decimal(rows[self.project_id]["revenue"]), Decimal(single["revenue"]))
        self.assertEqual(Decimal(rows[self.project_id]["total_cost"]), Decimal(single["total_cost"]))
        self.assertEqual(Decimal(rows[self.project_id]["gross_profit"]), Decimal(single["gross_profit"]))

    def test_portfolio_numbers_from_posted_documents(self):
        report = project_profitability_report(self.company)
        rows = {row["project_id"]: row for row in report["rows"]}
        row = rows[self.project_id]
        # مستخلص 50 × 1,000 = 50,000، ومواد 10×50 + 2×70 = 640.
        self.assertEqual(row["revenue"], "50000.00")
        self.assertEqual(row["total_cost"], "640.00")
        self.assertEqual(row["gross_profit"], "49360.00")
        empty = rows[self.empty_project_id]
        self.assertEqual(empty["revenue"], "0.00")
        self.assertEqual(empty["gross_profit"], "0.00")
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["totals"]["gross_profit"], "49360.00")
        self.assertEqual(report["loss_projects"], 0)

    def test_endpoints_and_export_specs_are_registered(self):
        self.assertEqual(reverse("patient-statement"), "/api/reports/patient-statement/")
        self.assertEqual(reverse("project-profitability"), "/api/reports/project-profitability/")
        self.assertIn("patient-statement", REPORT_SPECS)
        self.assertIn("project-profitability", REPORT_SPECS)
