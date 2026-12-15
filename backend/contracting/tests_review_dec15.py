"""مراجعة 15/12/2026 — الدفعة 12: حذف مقاول باطن، حذف عقد له مستخلصات،
وتجميد هوية/قيم مستندات المقاولات بعد وجود مستندات مرحّلة.

1) حذف مقاول باطن كان يمسح بقاعدة CASCADE عقوده وشهاداته ودفعاته
   ومحجوزه — وقيود هذه المستندات تبقى في الدفتر يتيمة بلا مستند مصدر.
2) عقد مقاولات مسودة له مستخلصات كان يُحذف فيُفكّ ربط المستخلصات
   (contract = SET_NULL) ويتجاوز سقف العقد.
3) مشروع/عقد/بند مقايسة: تعديل العميل والفرع والميزانية والسعر
   والكمية بعد وجود مستندات مرحّلة يغيّر أرقامًا رُحّلت فعلًا.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.models import (
    BOQItem,
    BillingLine,
    Contract,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
)
from contracting.tests import make_company
from partners.services import create_customer_with_opening


class SubcontractorDeleteGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع أول")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=Decimal("5000"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        SubcontractorCertificate.objects.create(
            company=self.company,
            contract=self.contract,
            certificate_date="2026-12-01",
            amount=Decimal("1000"),
        )

    def test_subcontractor_with_documents_cannot_be_deleted(self):
        resp = self.client.delete(f"/api/contracting/subcontractors/{self.subcontractor.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(Subcontractor.objects.filter(pk=self.subcontractor.pk).exists())
        self.assertTrue(SubcontractorContract.objects.filter(pk=self.contract.pk).exists())
        self.assertTrue(SubcontractorCertificate.objects.filter(contract=self.contract).exists())

    def test_empty_subcontractor_is_still_deletable(self):
        empty = Subcontractor.objects.create(company=self.company, name="مقاول بلا عقود")
        resp = self.client.delete(f"/api/contracting/subcontractors/{empty.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Subcontractor.objects.filter(pk=empty.pk).exists())


class ContractDeleteGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="مشروع", client=self.customer
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.DRAFT,
        )

    def test_draft_contract_with_billings_cannot_be_deleted(self):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date="2026-12-01",
            amount=Decimal("10000"),
        )
        resp = self.client.delete(f"/api/contracting/contracts/{self.contract.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(Contract.objects.filter(pk=self.contract.pk).exists())
        billing.refresh_from_db()
        self.assertEqual(billing.contract_id, self.contract.pk)

    def test_draft_contract_without_billings_is_still_deletable(self):
        resp = self.client.delete(f"/api/contracting/contracts/{self.contract.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Contract.objects.filter(pk=self.contract.pk).exists())


class PostedDocumentFreezeTests(TestCase):
    """تعديل هوية/قيم المستند بعد ترحيل مستند تابع يغيّر أرقامًا مرحّلة."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل أول", opening_balance=0)
        self.customer2 = create_customer_with_opening(company=self.company, name="عميل ثانٍ", opening_balance=0)
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.customer,
            budget=Decimal("500000"),
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            unit="م2",
            quantity=Decimal("100"),
            unit_price=Decimal("500"),
        )
        self.billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date="2026-12-01",
            amount=Decimal("10000"),
            status=ProgressBilling.Status.SUBMITTED,
        )
        BillingLine.objects.create(
            billing=self.billing,
            boq_item=self.boq,
            executed_quantity=Decimal("10"),
            unit_price=Decimal("500"),
        )

    def test_project_client_frozen_after_posted_billing(self):
        resp = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/",
            {"client": self.customer2.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.project.refresh_from_db()
        self.assertEqual(self.project.client_id, self.customer.pk)

    def test_project_budget_frozen_after_posted_billing(self):
        resp = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/",
            {"budget": "999999"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.project.refresh_from_db()
        self.assertEqual(self.project.budget, Decimal("500000"))

    def test_contract_amount_frozen_after_posted_billing(self):
        resp = self.client.patch(
            f"/api/contracting/contracts/{self.contract.pk}/",
            {"amount": "500000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal("100000"))

    def test_boq_item_price_frozen_after_posted_billing_line(self):
        resp = self.client.patch(
            f"/api/contracting/boq-items/{self.boq.pk}/",
            {"unit_price": "900"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.boq.refresh_from_db()
        self.assertEqual(self.boq.unit_price, Decimal("500"))

    def test_draft_only_billing_leaves_project_editable(self):
        """الجمود على المرحّل فقط: مسودة مستخلص لا تمنع تصحيح بيانات المشروع."""
        self.billing.status = ProgressBilling.Status.DRAFT
        self.billing.save(update_fields=["status"])
        resp = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/",
            {"budget": "600000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.project.refresh_from_db()
        self.assertEqual(self.project.budget, Decimal("600000"))
