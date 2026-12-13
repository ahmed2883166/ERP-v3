"""تحقق بيانات المشروع والعقد في المقاولات — لا ميزانية سالبة ولا تواريخ مقلوبة."""

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.tests import make_company

PROJECTS = "/api/contracting/projects/"
CONTRACTS = "/api/contracting/contracts/"


class ProjectValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_negative_budget_is_rejected(self):
        resp = self.client.post(
            PROJECTS,
            {"name": "مشروع بميزانية سالبة", "budget": "-500000", "status": "PLANNING"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("budget", resp.json())

    def test_project_ending_before_start_is_rejected(self):
        resp = self.client.post(
            PROJECTS,
            {
                "name": "مشروع بتواريخ مقلوبة",
                "budget": "100000",
                "start_date": "2027-06-01",
                "end_date": "2027-01-01",
                "status": "PLANNING",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("end_date", resp.json())

    def test_patch_end_date_before_stored_start_is_rejected(self):
        created = self.client.post(
            PROJECTS,
            {
                "name": "مشروع سليم",
                "budget": "100000",
                "start_date": "2027-01-01",
                "end_date": "2027-06-30",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(f"{PROJECTS}{created.data['id']}/", {"end_date": "2026-12-01"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("end_date", resp.json())

    def test_patch_budget_to_negative_is_rejected(self):
        created = self.client.post(PROJECTS, {"name": "مشروع سليم ٢", "budget": "1000"}, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(f"{PROJECTS}{created.data['id']}/", {"budget": "-1"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("budget", resp.json())

    def test_zero_budget_and_open_dates_are_accepted(self):
        resp = self.client.post(
            PROJECTS,
            {"name": "مشروع بلا ميزانية", "budget": "0", "start_date": "2027-01-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class ContractMoneyValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        project = self.client.post(PROJECTS, {"name": "مشروع العقد", "budget": "1000"}, format="json")
        self.assertEqual(project.status_code, 201, project.content)
        self.project_id = project.data["id"]

    def _payload(self, **extra):
        data = {"project": self.project_id, "title": "عقد تحقق", "amount": "1000", "status": "DRAFT"}
        data.update(extra)
        return data

    def test_negative_contract_amount_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(amount="-1000"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.json())

    def test_retention_rate_above_100_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(retention_rate="120"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retention_rate", resp.json())

    def test_negative_retention_rate_is_rejected(self):
        resp = self.client.post(CONTRACTS, self._payload(retention_rate="-1"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retention_rate", resp.json())
