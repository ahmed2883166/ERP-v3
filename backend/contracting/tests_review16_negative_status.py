"""مراجعة 2026-12-13 — القسم الخامس/ثانيًا، البندان 14 و16.

14: بنود مقايسة وبنود عقد مقاول باطن بقيم سالبة.
16: حالة المشروع/العقد قابلة للكتابة مباشرة بلا فحص انتقال.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.models import Contract, Project
from modules.services import activate_activity
from partners.services import create_customer_with_opening
from retail.tests import make_company


class ContractingGuardsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        activate_activity(self.company, "contracting")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.client_obj = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.today = str(datetime.date.today())
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.client_obj,
            start_date=datetime.date.today(),
            status=Project.Status.PLANNING,
        )

    def test_negative_boq_quantity_is_400(self):
        response = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project.pk,
                "code": "B1",
                "description": "بند",
                "unit": "م",
                "quantity": "-10",
                "unit_price": "100",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_negative_boq_unit_price_is_400(self):
        response = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project.pk,
                "code": "B2",
                "description": "بند",
                "unit": "م",
                "quantity": "1",
                "unit_price": "-100",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_project_status_cannot_jump(self):
        response = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/", {"status": "COMPLETED"}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, Project.Status.PLANNING)

    def test_project_status_allowed_transition(self):
        response = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/", {"status": "ACTIVE"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_contract_status_cannot_jump(self):
        contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد",
            amount=Decimal("1000"),
            start_date=datetime.date.today(),
            status=Contract.Status.DRAFT,
        )
        response = self.client.patch(
            f"/api/contracting/contracts/{contract.pk}/", {"status": "COMPLETED"}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
