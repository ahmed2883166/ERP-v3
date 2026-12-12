"""اختبارات أثر التدقيق في المقاولات: مين عمل إيه، على أي مستند، وبأي مبلغ.

القيود المالية كانت مسجّلة أصلًا من طبقة المحاسبة (journal_entry / post).
الناقص هو حدث الحالة نفسه: اعتماد مستخلص، اعتماد شهادة مقاول باطن،
تحصيل، عكس، صرف مواد — فتُثبت هذه الاختبارات وجوده ومن قام به ومن أي
حالة إلى أي حالة، بلا تكرار لقيد الترحيل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from partners.services import create_customer_with_opening, create_supplier_with_opening
from treasury.models import TreasuryAccount

from .models import ProgressBilling, SubcontractorContract

from .tests import make_approver, make_company


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("created_at", "pk"))


class ContractingAuditTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل المشروع", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.today = str(datetime.date.today())
        self.project_id = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج سكني", "client": self.customer.pk, "budget": "500000", "status": "ACTIVE"},
            format="json",
        ).data["id"]
        self.contract_id = self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "title": "عقد البرج",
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

    def _billing(self, qty="40"):
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "contract": self.contract_id,
                "billing_date": self.today,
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
        self.assertIn(resp.status_code, (200, 201), resp.content)
        return resp.data

    def test_submit_and_approve_log_the_state_change_with_the_actor(self):
        billing = self._billing()
        self._act(self.user, f"/api/contracting/billings/{billing['id']}/submit/")
        self._act(self.approver, f"/api/contracting/billings/{billing['id']}/approve/")

        # أحداث المستند: إنشاء من الواجهة، بنوده المطبَّقة، ثم التقديم والاعتماد.
        rows = events(self.company, "progress_billing", billing["id"])
        self.assertEqual([row.action for row in rows], ["update", "create", "submit", "approve"])

        submit, approve = rows[-2], rows[-1]
        self.assertEqual(submit.user, self.user)
        self.assertEqual(submit.details["status_from"], "DRAFT")
        self.assertEqual(submit.details["status_to"], "SUBMITTED")

        self.assertEqual(approve.user, self.approver)
        # الرقم يُستهلك عند التقديم/الاعتماد لا عند الإنشاء: المقارنة برقم المستخلص بعد الترحيل.
        approved = ProgressBilling.objects.get(pk=billing["id"])
        self.assertEqual(approved.number, "BILL-00001")
        self.assertEqual(approve.label, approved.number)
        self.assertEqual(approve.details["status_from"], "SUBMITTED")
        self.assertEqual(approve.details["status_to"], "APPROVED")
        self.assertEqual(Decimal(approve.details["gross"]), Decimal("40000"))
        self.assertEqual(Decimal(approve.details["retention_amount"]), Decimal("4000"))
        self.assertEqual(Decimal(approve.details["net_amount"]), Decimal("36000"))
        self.assertTrue(approve.details["journal_entry"])

        # القيد نفسه مسجّل من طبقة المحاسبة، ولم يُستبدل بحدث الحالة.
        journals = AuditLog.objects.filter(company=self.company, resource_type="journal_entry", action="post")
        self.assertTrue(journals.exists())

    def test_collect_logs_the_collection_and_the_billing_status(self):
        billing = self._billing()
        self._act(self.user, f"/api/contracting/billings/{billing['id']}/submit/")
        self._act(self.approver, f"/api/contracting/billings/{billing['id']}/approve/")
        self._act(
            self.user,
            f"/api/contracting/billings/{billing['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "collection_date": self.today,
                "amount": "36000",
            },
        )

        rows = events(self.company, "billing_collection")
        self.assertEqual(len(rows), 1, [r.details for r in rows])
        row = rows[0]
        self.assertEqual(row.action, "create")
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.details["billing"], billing["id"])
        self.assertEqual(row.details["billing_number"], ProgressBilling.objects.get(pk=billing["id"]).number)
        self.assertEqual(Decimal(row.details["amount"]), Decimal("36000"))
        self.assertEqual(row.details["billing_status_after"], "PAID")

    def test_reverse_billing_logs_who_reversed_it(self):
        billing = self._billing()
        self._act(self.user, f"/api/contracting/billings/{billing['id']}/submit/")
        self._act(self.approver, f"/api/contracting/billings/{billing['id']}/approve/")
        self._act(self.approver, f"/api/contracting/billings/{billing['id']}/reverse/")

        rows = events(self.company, "progress_billing", billing["id"])
        self.assertEqual([row.action for row in rows], ["update", "create", "submit", "approve", "reverse"])
        reverse = rows[-1]
        self.assertEqual(reverse.user, self.approver)
        self.assertEqual(reverse.details["status_from"], "APPROVED")
        self.assertEqual(reverse.details["status_to"], "REVERSED")

    def test_approve_subcontractor_certificate_logs_retention_and_approver(self):
        sub_id = self.client.post(
            "/api/contracting/subcontractors/",
            {"name": "مقاول حدادة", "supplier": self.supplier.pk, "specialty": "حدادة", "is_active": True},
            format="json",
        ).data["id"]
        contract_id = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": sub_id,
                "project": self.project_id,
                "title": "أعمال حدادة",
                "amount": "50000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        ).data["id"]
        cert = self.client.post(
            "/api/contracting/subcontractor-certificates/",
            {"contract": contract_id, "certificate_date": self.today, "amount": "10000"},
            format="json",
        )
        self.assertEqual(cert.status_code, 201, cert.content)
        self._act(self.approver, f"/api/contracting/subcontractor-certificates/{cert.data['id']}/approve/")

        rows = events(self.company, "subcontractor_certificate", cert.data["id"])
        self.assertEqual([row.action for row in rows], ["create", "approve"], [r.details for r in rows])
        approve = rows[-1]
        self.assertEqual(approve.user, self.approver)
        self.assertEqual(approve.details["status_from"], "DRAFT")
        self.assertEqual(approve.details["status_to"], "APPROVED")
        self.assertEqual(Decimal(approve.details["amount"]), Decimal("10000"))
        self.assertEqual(Decimal(approve.details["retention_amount"]), Decimal("1000"))
        self.assertEqual(approve.details["contract_number"], SubcontractorContract.objects.get(pk=contract_id).number)

    def test_viewset_edits_of_master_data_are_logged_with_changes(self):
        created = events(self.company, "project", self.project_id)
        self.assertEqual([row.action for row in created], ["create"])
        self.assertEqual(created[0].user, self.user)
        self.assertEqual(created[0].details["snapshot"]["budget"], "500000.00")

        resp = self.client.patch(f"/api/contracting/projects/{self.project_id}/", {"budget": "650000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = events(self.company, "project", self.project_id)
        self.assertEqual([row.action for row in rows], ["create", "update"])
        change = {item["field"]: item for item in rows[-1].details["changes"]}["budget"]
        self.assertEqual(change["old"], "500000.00")
        self.assertEqual(change["new"], "650000.00")
