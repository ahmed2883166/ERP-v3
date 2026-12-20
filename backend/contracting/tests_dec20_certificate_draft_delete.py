"""حذف مسودة شهادة مقاول باطن — مخرج مانع الإقفال (بند ٧١).

العيب: مانع الإقفال يطلب «اعتمد الشهادة أو احذفها قبل الإقفال»، لكن حذف
الشهادة كان مرفوضًا في كل الحالات — فمسودة بتاريخ فترة مقفلة تحبس الإقفال
بلا مخرج (الاعتماد يرحّل في فترة مقفلة، والحذف مرفوض).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from contracting.models import Project, Subcontractor, SubcontractorCertificate, SubcontractorContract
from contracting.services import create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


class DraftCertificateDeleteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع مسودة")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد مسودة",
            amount=D("10000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.draft = create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=datetime.date(YEAR, 12, 10),
            amount=D("1000"),
            user=self.user,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_draft_certificate_can_be_deleted(self):
        response = self.client.delete(f"/api/contracting/subcontractor-certificates/{self.draft.pk}/")
        self.assertEqual(response.status_code, 204, getattr(response, "data", None))
        self.assertFalse(SubcontractorCertificate.objects.filter(pk=self.draft.pk).exists())

    def test_approved_certificate_delete_still_refused(self):
        from contracting.services import approve_subcontractor_certificate

        approve_subcontractor_certificate(self.draft.pk, company=self.company, actor=self.approver)
        response = self.client.delete(f"/api/contracting/subcontractor-certificates/{self.draft.pk}/")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(SubcontractorCertificate.objects.filter(pk=self.draft.pk).exists())
