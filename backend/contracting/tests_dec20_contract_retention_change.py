"""تغيير نسبة محجوز الضمان في العقد (بند ٦٩ — قرار المراجع).

- عقد عليه مستخلص مرحّل: تغيير النسبة مرفوض (قفل قائم في ``validate``).
- عقد عليه مستخلص مسودة فقط: النسبة الجديدة تسري على المسودة تلقائيًا،
  فلا تبقى محبوسة على نسبة قديمة يرفضها حارس الاعتماد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.models import BillingLine, BOQItem, Contract, Project, ProgressBilling
from contracting.services import approve_billing
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year

D = Decimal
YEAR = 2026


class ContractRetentionChangeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع النسبة")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد النسبة",
            amount=D("100000"),
            retention_rate=D("5"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=D("100"),
            unit_price=D("1000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _draft_billing(self):
        response = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project.pk,
                "contract": self.contract.pk,
                "billing_date": str(datetime.date(YEAR, 5, 10)),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))
        return ProgressBilling.objects.get(pk=response.data["id"])

    def _raise_rate(self):
        return self.client.patch(
            f"/api/contracting/contracts/{self.contract.pk}/", {"retention_rate": "10"}, format="json"
        )

    def test_raise_rate_updates_draft_billing(self):
        billing = self._draft_billing()
        self.assertEqual(billing.retention_rate, D("5.00"))
        response = self._raise_rate()
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        billing.refresh_from_db()
        self.assertEqual(billing.retention_rate, D("10.00"))
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D("100"), unit_price=D("1000")
        )
        approved = approve_billing(billing.pk, company=self.company, actor=self.approver)
        approved.refresh_from_db()
        self.assertEqual(approved.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(approved.retention_amount, D("10000.00"))

    def test_raise_rate_with_approved_billing_is_refused(self):
        billing = self._draft_billing()
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D("100"), unit_price=D("1000")
        )
        approve_billing(billing.pk, company=self.company, actor=self.approver)
        response = self._raise_rate()
        self.assertEqual(response.status_code, 400)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.retention_rate, D("5.00"))
