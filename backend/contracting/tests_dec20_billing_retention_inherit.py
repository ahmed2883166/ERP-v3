"""نسبة محجوز الضمان في المستخلص تتبع العقد (بند ٦٩).

العيب: ``ProgressBilling.retention_rate`` افتراضي ٥٪ ولا يرث نسبة العقد،
ولا شيء يمنع اعتماد مستخلص بنسبة أقل (أو صفر) على عقد نسبته ١٠٪ — فيبقى
جزء من محجوز الضمان غير محتجز بصمت ويخالف شرط العقد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from contracting.models import BillingLine, BOQItem, Contract, Project, ProgressBilling
from contracting.services import approve_billing
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year

D = Decimal
YEAR = 2026


class BillingRetentionInheritTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع محجوز")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد محجوز",
            amount=D("100000"),
            retention_rate=D("10"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=D("10"),
            unit_price=D("10000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_billing(self, **extra):
        payload = {
            "project": self.project.pk,
            "contract": self.contract.pk,
            "billing_date": str(datetime.date(YEAR, 5, 10)),
        }
        payload.update(extra)
        return self.client.post("/api/contracting/billings/", payload, format="json")

    def _approve(self, billing):
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D("10"), unit_price=D("10000")
        )
        return approve_billing(billing.pk, company=self.company, actor=self.approver)

    def test_create_without_rate_inherits_contract_rate(self):
        response = self._create_billing()
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))
        billing = ProgressBilling.objects.get(pk=response.data["id"])
        self.assertEqual(billing.retention_rate, D("10.00"))

    def test_approve_refuses_rate_below_contract(self):
        response = self._create_billing(retention_rate="0")
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))
        billing = ProgressBilling.objects.get(pk=response.data["id"])
        with self.assertRaisesMessage(ValueError, "أقل من نسبة العقد"):
            self._approve(billing)

    def test_approve_accepts_contract_rate(self):
        response = self._create_billing()
        billing = ProgressBilling.objects.get(pk=response.data["id"])
        approved = self._approve(billing)
        approved.refresh_from_db()
        self.assertEqual(approved.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(approved.retention_amount, D("10000.00"))
