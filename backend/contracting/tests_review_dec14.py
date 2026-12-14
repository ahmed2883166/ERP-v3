"""مراجعة 14/12/2026 — حذف مشروع مقاولات، وإرجاع عقد مقاول باطن لمسودة.

1) حذف مشروع كان يمسح بقاعدة CASCADE عقوده وبنود مقايسته ومستخلصاته
   وشهادات مقاولي الباطن ومصروفاته — وقيود هذه المستندات تبقى في الدفتر
   يتيمة بلا مستند مصدر. الآن: مشروع عليه مستندات لا يُحذف.
2) عقد مقاول باطن خرج من المسودة كان يُرجَع إلى مسودة (status في
   المحرّر) فيصير حذفه مسموحًا، فيُمسح بشهاداته ودفعاته ويبقى قيودها.
   الآن: العودة لمسودة مرفوضة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.models import Contract, Project, Subcontractor, SubcontractorContract
from contracting.tests import make_company


class ProjectDeleteGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع أول")

    def test_project_with_documents_cannot_be_deleted(self):
        Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد أول",
            amount=Decimal("1000"),
            status=Contract.Status.ACTIVE,
        )
        resp = self.client.delete(f"/api/contracting/projects/{self.project.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.assertTrue(Contract.objects.filter(project=self.project).exists())

    def test_empty_project_is_still_deletable(self):
        resp = self.client.delete(f"/api/contracting/projects/{self.project.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())


class SubcontractBackToDraftTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع ثانٍ")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد باطن",
            amount=Decimal("5000"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def test_active_subcontract_cannot_return_to_draft(self):
        resp = self.client.patch(
            f"/api/contracting/subcontractor-contracts/{self.contract.pk}/",
            {"status": SubcontractorContract.Status.DRAFT},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, SubcontractorContract.Status.ACTIVE)
