"""اختبارات fixes9 — قيود المقاولات تتبع فرع المشروع.

اعتماد المستخلص وشهادة مقاول الباطن والإفراج عن المحجوز كانت
تُرحَّل بلا فرع فتختفي من ميزان مراجعة فرع محدد. الآن المشروع
له فرع اختياري وقيوده ترثه؛ مشروع بلا فرع يبقى على مستوى
الشركة (كل الفروع فقط).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import trial_balance
from contracting.models import (
    BOQItem,
    Contract,
    ProgressBilling,
    BillingLine,
    Project,
    Subcontractor,
    SubcontractorContract,
)
from contracting.services import (
    approve_billing,
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    release_retention,
)
from contracting.tests import make_company
from core.models import Branch, User
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening, create_supplier_with_opening


def tb_balance(company, code, branch=None):
    rows = {r["code"]: Decimal(r["balance"]) for r in trial_balance(company, branch=branch)["rows"]}
    return rows.get(code, Decimal("0"))


class ContractingBranchJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)

    def _project(self, branch, name="برج"):
        project = Project.objects.create(
            company=self.company, branch=branch, name=name, client=self.customer, status="ACTIVE"
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number=f"C-{project.pk}",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("10"),
            status="ACTIVE",
        )
        boq = BOQItem.objects.create(
            company=self.company,
            project=project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )
        return project, contract, boq

    def _billing(self, project, contract, boq, qty="40"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            number=f"PB-{project.pk}",
            billing_date=self.today,
            retention_rate=Decimal("10"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000")
        )
        return billing

    def test_billing_and_retention_journals_carry_project_branch(self):
        project, contract, boq = self._project(self.branch)
        billing = approve_billing(self._billing(project, contract, boq).pk, actor=self.user, company=self.company)
        # مستخلص 40000، محجوز 4000، صافي 36000 — القيد بفرع المشروع.
        self.assertEqual(billing.journal_entry.branch_id, self.branch.pk)
        self.assertEqual(tb_balance(self.company, "4300", self.branch), Decimal("-40000"))
        self.assertEqual(tb_balance(self.company, "4300", self.branch_b), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "4300"), Decimal("-40000"))

        release = release_retention(
            billing.pk, Decimal("4000"), release_date=self.today, actor=self.user, company=self.company
        )
        self.assertEqual(release.journal_entry.branch_id, self.branch.pk)
        # بعد الإفراج: 1310 يتصفّر في ميزان الفرع، و1100 = 40000.
        self.assertEqual(tb_balance(self.company, "1310", self.branch), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "1100", self.branch), Decimal("40000"))
        self.assertEqual(tb_balance(self.company, "1100", self.branch_b), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "1100"), Decimal("40000"))

    def test_subcontractor_certificate_journal_carries_project_branch(self):
        project, _contract, _boq = self._project(self.branch)
        sub = Subcontractor.objects.create(
            company=self.company, name="مقاول حدادة", supplier=self.supplier, is_active=True
        )
        sub_contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=project,
            number="SC-1",
            title="حدادة",
            amount=Decimal("50000"),
            status="ACTIVE",
        )
        cert = create_subcontractor_certificate(
            company=self.company,
            contract=sub_contract,
            certificate_date=self.today,
            amount=Decimal("20000"),
            user=self.user,
        )
        cert = approve_subcontractor_certificate(cert.pk, actor=self.approver, company=self.company)
        self.assertEqual(cert.journal_entry.branch_id, self.branch.pk)
        self.assertEqual(tb_balance(self.company, "6300", self.branch), Decimal("20000"))
        self.assertEqual(tb_balance(self.company, "6300", self.branch_b), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "6300"), Decimal("20000"))

    def test_branchless_project_journals_company_level_only(self):
        project, contract, boq = self._project(None)
        billing = approve_billing(self._billing(project, contract, boq).pk, actor=self.user, company=self.company)
        self.assertIsNone(billing.journal_entry.branch_id)
        self.assertEqual(tb_balance(self.company, "4300", self.branch), Decimal("0"))
        self.assertEqual(tb_balance(self.company, "4300"), Decimal("-40000"))

    def test_project_branch_must_belong_to_company(self):
        other = create_company_with_setup(name="شركة أخرى")
        foreign_branch = other.branches.filter(is_main=True).first()
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/contracting/projects/",
            {"name": "مشروع", "branch": foreign_branch.pk, "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = client.post(
            "/api/contracting/projects/",
            {"name": "مشروع", "branch": self.branch_b.pk, "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch_b.pk)
