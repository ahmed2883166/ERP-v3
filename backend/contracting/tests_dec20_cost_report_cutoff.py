"""بند ٧٩ — تقرير تكلفة المشروع بتاريخ قطع + EAC/ETC من الالتزامات الموقّعة.

قبل الإصلاح كان `project_cost_report` يجمع كل مستند مرحّل مهما كان تاريخه،
فلا يمكن قراءة تكلفة المشروع حتى تاريخ (٣٠ نوفمبر مثلًا)، ولا يوجد تقدير
للتكلفة عند الإتمام. بعد الإصلاح:
- `date_to` يقصّ كل مجموعة مستندات بتاريخ مستندها.
- بلا `date_to` النتيجة تبقى كما هي حرفيًا (نفس الاستعلامات ونفس القيم).
- `estimate_to_complete` = المتبقي على عقود مقاولي الباطن السارية،
  و`estimate_at_completion` = المنفَق + المتبقي، و`forecast_variance` =
  الميزانية − EAC.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from retail.models import Product
from treasury.models import TreasuryAccount

from .models import (
    DirectExpense,
    MaterialIssue,
    Project,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
)
from .services import project_cost_report
from .tests import make_approver, make_company

NOV = datetime.date(2026, 11, 30)
DEC = datetime.date(2026, 12, 20)


class ProjectCostReportCutoffTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="برج سكني",
            status="ACTIVE",
            budget=D("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM",
            purchase_price=D("50"),
            sale_price=D("100"),
            cost_method="FIFO",
        )
        self._issue("MI-NOV", datetime.date(2026, 11, 10), D("1000"))
        self._issue("MI-DEC", datetime.date(2026, 12, 10), D("2000"))
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("50000"),
        )
        DirectExpense.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            treasury_account=self.cash,
            expense_date=datetime.date(2026, 12, 5),
            amount=D("500"),
            description="نقل",
            status=DirectExpense.Status.POSTED,
            number="DE-DEC",
        )
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول نجارة")
        self.sub_contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            number="SC-1",
            title="أعمال نجارة",
            amount=D("50000"),
            start_date=datetime.date(2026, 11, 1),
            status=SubcontractorContract.Status.ACTIVE,
        )
        SubcontractorCertificate.objects.create(
            company=self.company,
            contract=self.sub_contract,
            number="CERT-1",
            certificate_date=datetime.date(2026, 11, 20),
            amount=D("20000"),
            status=SubcontractorCertificate.Status.APPROVED,
        )

    def _issue(self, number, day, cost):
        return MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=D("1"),
            issue_date=day,
            number=number,
            status=MaterialIssue.Status.POSTED,
            total_cost=cost,
        )

    # ————— القطع بتاريخ —————

    def test_cutoff_reads_only_documents_up_to_the_date(self):
        report = project_cost_report(self.project, date_to=NOV)
        self.assertEqual(report["date_to"], "2026-11-30")
        self.assertEqual(report["materials_cost"], D("1000.00"))  # نوفمبر فقط
        self.assertEqual(report["direct_expenses"], D("0.00"))  # مصروف ديسمبر خارج القطع
        self.assertEqual(report["subcontractor_cost"], D("20000.00"))  # شهادة ٢٠ نوفمبر
        self.assertEqual(report["total_cost"], D("21000.00"))

    def test_full_report_still_includes_everything(self):
        report = project_cost_report(self.project, date_to=DEC)
        self.assertEqual(report["materials_cost"], D("3000.00"))
        self.assertEqual(report["direct_expenses"], D("500.00"))
        self.assertEqual(report["total_cost"], D("23500.00"))

    def test_without_date_to_the_report_is_unchanged(self):
        report = project_cost_report(self.project)
        self.assertEqual(report["date_to"], "")
        self.assertEqual(report["materials_cost"], D("3000.00"))
        self.assertEqual(report["direct_expenses"], D("500.00"))
        self.assertEqual(report["subcontractor_cost"], D("20000.00"))
        self.assertEqual(report["total_cost"], D("23500.00"))

    # ————— EAC/ETC —————

    def test_estimate_to_complete_is_the_remaining_subcontract_commitment(self):
        report = project_cost_report(self.project)
        # عقد ٥٠,٠٠٠ − معتمد ٢٠,٠٠٠ = ٣٠,٠٠٠ متبقي
        self.assertEqual(report["estimate_to_complete"], D("30000.00"))
        self.assertEqual(report["estimate_at_completion"], D("53500.00"))  # 23,500 + 30,000
        self.assertEqual(report["forecast_variance"], D("46500.00"))  # 100,000 − 53,500

    def test_fully_certified_contract_adds_no_estimate_to_complete(self):
        SubcontractorCertificate.objects.create(
            company=self.company,
            contract=self.sub_contract,
            number="CERT-2",
            certificate_date=datetime.date(2026, 12, 1),
            amount=D("30000"),
            status=SubcontractorCertificate.Status.APPROVED,
        )
        report = project_cost_report(self.project)
        self.assertEqual(report["estimate_to_complete"], D("0.00"))
        self.assertEqual(report["estimate_at_completion"], D("53500.00"))

    def test_completed_contract_is_not_a_commitment(self):
        self.sub_contract.status = SubcontractorContract.Status.COMPLETED
        self.sub_contract.save(update_fields=["status"])
        report = project_cost_report(self.project)
        self.assertEqual(report["estimate_to_complete"], D("0.00"))

    # ————— الواجهة —————

    def test_api_accepts_a_cutoff_date(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(f"/api/contracting/projects/{self.project.pk}/cost_report/", {"date_to": "2026-11-30"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(D(str(resp.data["materials_cost"])), D("1000.00"))
        self.assertEqual(resp.data["date_to"], "2026-11-30")

    def test_api_without_a_cutoff_keeps_the_live_report(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(f"/api/contracting/projects/{self.project.pk}/cost_report/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(D(str(resp.data["materials_cost"])), D("3000.00"))
        self.assertEqual(resp.data["date_to"], "")

    def test_api_rejects_a_malformed_cutoff_date(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(f"/api/contracting/projects/{self.project.pk}/cost_report/", {"date_to": "30-11-2026"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("date_to", resp.data)

    # ————— ١٨٣: مستخلص عُكس بعد تاريخ التقرير —————

    def test_billing_reversed_after_the_report_date_still_counts(self):
        from accounting.models import JournalEntry

        from .models import ProgressBilling

        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            billing_date=datetime.date(2026, 11, 15),
            amount=D("7000"),
            net_amount=D("7000"),
            number="PB-1",
            status=ProgressBilling.Status.REVERSED,
        )
        original = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 11, 15),
            description="استحقاق مستخلص",
            source_type="progress_billing",
            source_id=str(billing.pk),
        )
        JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 12, 10),
            description="عكس مستخلص",
            source_type="progress_billing",
            source_id=str(billing.pk),
            reversal_of=original,
        )
        billing.journal_entry = original
        billing.save(update_fields=["journal_entry"])

        # تقرير فترة قبل العكس: المستخلص كان ساريًا، فيظهر إيراده.
        self.assertEqual(project_cost_report(self.project, date_to=NOV)["revenue"], D("7000.00"))
        # تقرير لاحق للعكس: لا يظهر.
        self.assertEqual(project_cost_report(self.project, date_to=DEC)["revenue"], D("0.00"))
        # التقرير اللحظي: لا يظهر (الحالة الحالية معكوسة).
        self.assertEqual(project_cost_report(self.project)["revenue"], D("0.00"))
