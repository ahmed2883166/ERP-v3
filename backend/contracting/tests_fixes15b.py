"""fixes15b: سقف العقد، سعر المقايسة، قفل المعتمَد/المرحّل، نقل السطور، بنود الباطن."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import User
from rest_framework.test import APIClient

from retail.models import Product

from .models import (
    BOQItem,
    BillingLine,
    Contract,
    MaterialIssue,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorContract,
    SubcontractorContractLine,
)
from .services import approve_billing
from .tests import make_company


class Fixes15bContractingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _ = make_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع", status="ACTIVE")
        self.project2 = Project.objects.create(company=self.company, branch=self.branch, name="مشروع2", status="ACTIVE")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("5"),
            status="ACTIVE",
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند",
            quantity=Decimal("1000"),
            unit_price=Decimal("200"),
        )

    def _billing(self, qty, number):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=self.today,
            retention_rate=Decimal("5"),
        )
        BillingLine.objects.create(
            billing=billing,
            boq_item=self.boq,
            executed_quantity=Decimal(qty),
            unit_price=Decimal("200"),
        )
        return billing

    def test_approve_billing_capped_by_contract_amount(self):
        over = self._billing("600", "BILL-OVER")  # 120,000 > عقد 100,000
        with self.assertRaises(ValueError):
            approve_billing(over.pk, actor=self.approver, company=self.company)
        over.refresh_from_db()
        self.assertEqual(over.status, ProgressBilling.Status.DRAFT)
        ok = self._billing("400", "BILL-OK")  # 80,000
        approve_billing(ok.pk, actor=self.approver, company=self.company)
        second = self._billing("150", "BILL-2")  # تراكمي 110,000
        with self.assertRaises(ValueError):
            approve_billing(second.pk, actor=self.approver, company=self.company)

    def test_billing_line_price_must_match_boq(self):
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project.pk,
                "contract": self.contract.pk,
                "billing_date": str(self.today),
                "retention_rate": "5",
                "lines": [{"boq_item": self.boq.pk, "executed_quantity": "10", "unit_price": "50"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number="BILL-PRICE",
            billing_date=self.today,
            retention_rate=Decimal("5"),
        )
        BillingLine.objects.create(
            billing=billing,
            boq_item=self.boq,
            executed_quantity=Decimal("10"),
            unit_price=Decimal("50"),
        )
        with self.assertRaises(ValueError):
            approve_billing(billing.pk, actor=self.approver, company=self.company)

    def test_approved_billing_fields_locked(self):
        billing = self._billing("250", "BILL-LOCK")  # 50,000
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        for payload in (
            {"project": self.project2.pk},
            {"retention_rate": "10"},
            {"billing_date": str(self.today - datetime.timedelta(days=1))},
            {"contract": None},
        ):
            resp = self.client.patch(f"/api/contracting/billings/{billing.pk}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
        billing.refresh_from_db()
        self.assertEqual(billing.project_id, self.project.pk)
        self.assertEqual(billing.retention_rate, Decimal("5.00"))
        self.assertEqual(billing.amount, Decimal("50000.00"))
        self.assertEqual(billing.retention_amount, Decimal("2500.00"))

    def test_billing_line_move_to_approved_blocked(self):
        approved = self._billing("250", "BILL-A")  # 50,000
        approve_billing(approved.pk, actor=self.approver, company=self.company)
        draft = self._billing("5", "BILL-D")
        line = draft.lines.get()
        resp = self.client.patch(f"/api/contracting/billing-lines/{line.pk}/", {"billing": approved.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        line.refresh_from_db()
        self.assertEqual(line.billing_id, draft.pk)
        approved.refresh_from_db()
        self.assertEqual(approved.amount, Decimal("50000.00"))
        self.assertEqual(approved.lines.count(), 1)

    def test_posted_material_issue_locked(self):
        product = Product.objects.create(company=self.company, name="أسمنت", sku="CEM-1")
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal("10"),
            issue_date=self.today,
            number="MI-1",
            status=MaterialIssue.Status.POSTED,
        )
        for payload in (
            {"quantity": "20"},
            {"project": self.project2.pk},
            {"issue_date": str(self.today - datetime.timedelta(days=1))},
        ):
            resp = self.client.patch(f"/api/contracting/material-issues/{issue.pk}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
        issue.refresh_from_db()
        self.assertEqual(issue.quantity, Decimal("10.000"))
        self.assertEqual(issue.project_id, self.project.pk)

    def test_subcontractor_lines_sum_and_move(self):
        sub = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        bad = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": sub.pk,
                "project": self.project.pk,
                "number": "SC-BAD",
                "title": "عقد",
                "amount": "50000",
                "status": "ACTIVE",
                "lines": [{"description": "بند", "quantity": "10", "unit_price": "4000"}],
            },
            format="json",
        )
        self.assertEqual(bad.status_code, 400, bad.content)
        active = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-A",
            title="ساري",
            amount=Decimal("50000"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        SubcontractorContractLine.objects.create(
            contract=active, description="بند", quantity=Decimal("10"), unit_price=Decimal("5000")
        )
        draft = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-D",
            title="مسودة",
            amount=Decimal("1000"),
            status=SubcontractorContract.Status.DRAFT,
        )
        line = SubcontractorContractLine.objects.create(
            contract=draft, description="بند", quantity=Decimal("1"), unit_price=Decimal("1000")
        )
        resp = self.client.patch(
            f"/api/contracting/subcontractor-contract-lines/{line.pk}/",
            {"contract": active.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        line.refresh_from_db()
        self.assertEqual(line.contract_id, draft.pk)
        # تفعيل مسودة بنودها لا تطابق قيمتها مرفوض أيضًا
        draft.amount = Decimal("2000")
        draft.save(update_fields=["amount"])
        resp = self.client.patch(
            f"/api/contracting/subcontractor-contracts/{draft.pk}/", {"status": "ACTIVE"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
