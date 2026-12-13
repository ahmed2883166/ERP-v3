"""ترقيم مستندات المقاولات عند الترحيل لا عند الإنشاء.

القواعد المحمية هنا:
- المسودة بلا رقم (`number=""`) وتُعرض «مسودة #<المعرّف>».
- الرقم يُستهلك عند الاعتماد/التقديم/الترحيل لا عند الإنشاء.
- لا ترحيل بتاريخ أقدم من آخر مستند مرحّل من النوع نفسه.
- بعد الترحيل لا حذف؛ الحذف للمسودات فقط.
- المسودات القديمة التي لها رقم تبقى كما هي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening

from .models import Contract, ProgressBilling, SubcontractorCertificate
from .tests import make_approver, make_company
from core.dates_ar import fmt_date_ar


class DeferredDocumentNumbersTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.today = datetime.date.today()
        self.project_id = self.client.post(
            "/api/contracting/projects/",
            {"name": "مشروع", "client": self.customer.pk, "budget": "500000", "status": "ACTIVE"},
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

    def _contract(self, status="DRAFT"):
        resp = self.client.post(
            "/api/contracting/contracts/",
            {"project": self.project_id, "title": "عقد", "amount": "100000", "retention_rate": "10", "status": status},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _billing(self, billing_date=None, qty="40"):
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "billing_date": str(billing_date or self.today),
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq_id, "executed_quantity": qty, "unit_price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _act(self, user, url, body=None):
        self.client.force_authenticate(user=user)
        resp = self.client.post(url, body or {}, format="json")
        self.client.force_authenticate(user=self.user)
        return resp

    def test_draft_contract_has_no_number_and_is_labelled_draft(self):
        contract = self._contract()
        self.assertEqual(contract["number"], "")
        self.assertEqual(contract["display_number"], f"مسودة #{contract['id']}")

    def test_contract_number_assigned_on_leaving_draft(self):
        contract = self._contract()
        resp = self.client.patch(f"/api/contracting/contracts/{contract['id']}/", {"status": "ACTIVE"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["number"], "CT-00001")

    def test_client_cannot_send_a_number(self):
        resp = self.client.post(
            "/api/contracting/contracts/",
            {"project": self.project_id, "number": "X-1", "title": "عقد", "amount": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("number", resp.data)

    def test_billing_number_assigned_on_submit_not_on_create(self):
        billing = self._billing()
        self.assertEqual(billing["number"], "")
        self.assertEqual(billing["display_number"], f"مسودة #{billing['id']}")

        submitted = self._act(self.user, f"/api/contracting/billings/{billing['id']}/submit/")
        self.assertEqual(submitted.status_code, 200, submitted.content)
        self.assertEqual(submitted.data["number"], "BILL-00001")

        approved = self._act(self.approver, f"/api/contracting/billings/{billing['id']}/approve/")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.data["number"], "BILL-00001")

    def test_billing_approved_directly_from_draft_gets_number(self):
        billing = self._billing()
        approved = self._act(self.approver, f"/api/contracting/billings/{billing['id']}/approve/")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.data["number"], "BILL-00001")

    def test_billing_posting_older_than_last_posted_is_refused(self):
        first = self._billing()
        self.assertEqual(self._act(self.approver, f"/api/contracting/billings/{first['id']}/approve/").status_code, 200)
        older = self._billing(billing_date=self.today - datetime.timedelta(days=1), qty="10")
        resp = self._act(self.approver, f"/api/contracting/billings/{older['id']}/approve/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(fmt_date_ar(self.today), str(resp.data))
        self.assertIn("أقدم تاريخ مسموح", str(resp.data))

    def test_certificate_number_assigned_on_approve(self):
        supplier = self.client.post(
            "/api/contracting/subcontractors/",
            {"name": "مقاول", "supplier": self._supplier().pk, "specialty": "حدادة", "is_active": True},
            format="json",
        ).data["id"]
        contract_id = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": supplier,
                "project": self.project_id,
                "title": "باطن",
                "amount": "50000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        ).data["id"]
        cert = self.client.post(
            "/api/contracting/subcontractor-certificates/",
            {"contract": contract_id, "certificate_date": str(self.today), "amount": "10000"},
            format="json",
        )
        self.assertEqual(cert.status_code, 201, cert.content)
        self.assertEqual(cert.data["number"], "")
        approved = self._act(self.approver, f"/api/contracting/subcontractor-certificates/{cert.data['id']}/approve/")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.data["number"], "SCT-00001")
        self.assertEqual(SubcontractorCertificate.objects.get(pk=cert.data["id"]).number, "SCT-00001")

    def test_posted_contract_cannot_be_deleted(self):
        contract = self._contract(status="ACTIVE")
        resp = self.client.delete(f"/api/contracting/contracts/{contract['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(Contract.objects.filter(pk=contract["id"]).exists())

    def test_draft_contract_can_be_deleted(self):
        contract = self._contract()
        resp = self.client.delete(f"/api/contracting/contracts/{contract['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Contract.objects.filter(pk=contract["id"]).exists())

    def test_legacy_draft_keeps_its_number(self):
        contract = Contract.objects.create(
            company=self.company,
            project_id=self.project_id,
            number="C-OLD-1",
            title="عقد قديم",
            amount=Decimal("1000"),
        )
        self.assertEqual(contract.display_number, "C-OLD-1")

    def test_two_drafts_can_share_the_empty_number(self):
        first = self._billing(qty="10")
        second = self._billing(qty="20")
        self.assertEqual(first["number"], "")
        self.assertEqual(second["number"], "")
        self.assertEqual(ProgressBilling.objects.filter(company=self.company, number="").count(), 2)

    def _supplier(self):
        from partners.services import create_supplier_with_opening

        return create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
