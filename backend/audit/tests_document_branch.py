"""فرع حدث التدقيق لمستندات المقاولات — بند المراجعة (بعد 850dacc).

مستندات المقاولات (عقد/مستخلص/بند/شهادة/إفراج) بلا حقل فرع: فرعها فرع
مشروعها. كان الغلاف والمزيج يقرآن `instance.branch` وحده، فيسقط الحدث
على فرع الفاعل: مدير الشركة يعمل على مستخلص فرع ثانٍ فيُكتب حدثه على
فرعه هو — يغيب عن الفرع الذي يملك المستند ويظهر في فرع لا يملكه.

هنا نُثبّت أن الحدث يأخذ فرع المستند عبر المسار المعلن على الموديل
(`audit_branch_field`)، وأن الحدود القديمة باقية: مستند بلا فرع يبقى
على فرع الفاعل، وفرع شركة أخرى لا يُكتب على الحدث.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from audit.services import audit_branch, document_branch
from core.models import Branch, User
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening
from permissions.services import assign_role

from contracting.models import (
    BillingLine,
    BOQItem,
    Contract,
    ContractingInvoiceAdjustmentItem,
    Project,
)
from contracting.tests import make_company


class DocumentBranchTests(TestCase):
    """قراءة فرع المستند من حقله المباشر أو مساره المعلن."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.project = Project.objects.create(
            company=cls.company,
            branch=cls.branch2,
            client=cls.customer,
            name="برج",
            budget=Decimal("1000"),
            status=Project.Status.ACTIVE,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.customer.refresh_from_db()
        self.project.refresh_from_db()

    def test_project_derived_document_takes_project_branch(self):
        contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100"),
            status=Contract.Status.ACTIVE,
        )
        self.assertEqual(document_branch(contract), self.branch2)

    def test_nested_path_reads_the_far_relation(self):
        """بند المستخلص: فرعه فرع مشروع مستخلصه لا مستخلصه وحده."""
        contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-2",
            title="عقد",
            amount=Decimal("100"),
            status=Contract.Status.ACTIVE,
        )
        billing = self.project.billings.create(
            company=self.company,
            contract=contract,
            number="P-1",
            billing_date=datetime.date.today(),
            retention_rate=Decimal("10"),
        )
        item = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=Decimal("10"),
            unit_price=Decimal("10"),
        )
        line = BillingLine.objects.create(
            billing=billing,
            boq_item=item,
            executed_quantity=Decimal("1"),
            unit_price=Decimal("10"),
        )
        self.assertEqual(document_branch(line), self.branch2)

    def test_document_without_branch_path_stays_branchless(self):
        """بند إضافة/خصم على مستوى العميل — لا مشروع له، فلا فرع مستند."""
        item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="نقل",
            kind=ContractingInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=ContractingInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("10"),
            account=get_account(self.company, "1000"),
        )
        self.assertIsNone(document_branch(item))

    def test_project_without_branch_leaves_document_branchless(self):
        project = Project.objects.create(
            company=self.company,
            branch=None,
            client=self.customer,
            name="مشروع قديم",
            budget=Decimal("10"),
            status=Project.Status.ACTIVE,
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number="C-3",
            title="عقد",
            amount=Decimal("10"),
            status=Contract.Status.ACTIVE,
        )
        self.assertIsNone(document_branch(contract))

    def test_audit_branch_prefers_document_branch_over_actor_branch(self):
        contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-4",
            title="عقد",
            amount=Decimal("10"),
            status=Contract.Status.ACTIVE,
        )
        self.assertEqual(
            audit_branch(user=self.user, company=self.company, document=contract),
            self.branch2,
        )

    def test_document_branch_of_other_company_is_not_used(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = Branch.objects.create(company=other_company, name="فرع الشركة الأخرى")
        other_project = Project.objects.create(
            company=other_company,
            branch=other_branch,
            client=create_customer_with_opening(company=other_company, name="عميل آخر", opening_balance=0),
            name="مشروع آخر",
            budget=Decimal("10"),
            status=Project.Status.ACTIVE,
        )
        other_contract = Contract.objects.create(
            company=other_company,
            project=other_project,
            number="C-9",
            title="عقد",
            amount=Decimal("10"),
            status=Contract.Status.ACTIVE,
        )
        self.assertIsNone(audit_branch(user=self.user, company=self.company, document=other_contract))


class ContractingAuditBranchTests(TestCase):
    """حدث الخدمة والواجهة على مستند فرع آخر: الفرع فرع المستند."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # مدير كل الفروع — يعمل على مستند فرع ثانٍ من فرعه الأول.
        self.admin = User.objects.create_user(
            username="admin-all",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        # مدير كل الفروع يعمل على فرع ثانٍ بترويسة الفرع — فرعه الشخصي يبقى الأول.
        self.client.credentials(HTTP_X_BRANCH=str(self.branch2.pk))
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.project_id = self.client.post(
            "/api/contracting/projects/",
            {
                "branch": self.branch2.pk,
                "name": "برج الفرع الثاني",
                "client": self.customer.pk,
                "budget": "500000",
                "status": "ACTIVE",
            },
            format="json",
        ).data["id"]
        self.contract_id = self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "title": "عقد",
                "amount": "100000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        ).data["id"]
        self.boq_id = self.client.post(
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
        ).data["id"]

    def _event(self, resource_type, action, object_id):
        return (
            AuditLog.objects.filter(
                company=self.company,
                resource_type=resource_type,
                action=action,
                object_id=object_id,
            )
            .order_by("-pk")
            .first()
        )

    def test_service_event_takes_project_branch(self):
        """اعتماد مستخلص فرع ثانٍ من مدير فرعه الأول."""
        billing = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "contract": self.contract_id,
                "billing_date": str(datetime.date.today()),
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq_id, "executed_quantity": "40", "unit_price": "1000"}],
            },
            format="json",
        ).data
        self.client.post(f"/api/contracting/billings/{billing['id']}/submit/", {}, format="json")
        resp = self.client.post(f"/api/contracting/billings/{billing['id']}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        approve = self._event("progress_billing", "approve", billing["id"])
        self.assertIsNotNone(approve)
        self.assertEqual(approve.user, self.admin)
        self.assertEqual(approve.branch, self.branch2)

        # حدث الإنشاء من الواجهة يأخذ الفرع نفسه.
        create = self._event("progress_billing", "create", billing["id"])
        self.assertIsNotNone(create)
        self.assertEqual(create.branch, self.branch2)

    def test_view_event_takes_project_branch(self):
        resp = self.client.patch(
            f"/api/contracting/contracts/{self.contract_id}/",
            {"title": "عقد معدَّل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self._event("contract", "update", self.contract_id)
        self.assertIsNotNone(update)
        self.assertEqual(update.branch, self.branch2)

    def test_branch_scoped_actor_still_writes_document_branch(self):
        """محاسب فرع ثانٍ على مستند فرعه: الفرع نفسه لا يتغيّر."""
        accountant = User.objects.create_user(
            username="acc-b2",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch2,
        )
        assign_role(accountant, self.roles["accountant"], self.company, self.branch2)
        self.client.force_authenticate(user=accountant)
        self.client.credentials()
        resp = self.client.patch(
            f"/api/contracting/contracts/{self.contract_id}/",
            {"title": "عقد معدَّل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self._event("contract", "update", self.contract_id)
        self.assertEqual(update.branch, self.branch2)
