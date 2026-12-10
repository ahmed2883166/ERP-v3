"""ترتيب تواريخ العقد: لا عقد ينتهي قبل أن يبدأ."""

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.tests import make_company


class ContractDateOrderTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        project = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج سكني", "budget": "500000", "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(project.status_code, 201, project.content)
        self.project_id = project.data["id"]

    def _payload(self, **extra):
        data = {
            "project": self.project_id,
            "number": "C-DATE",
            "title": "عقد التواريخ",
            "amount": "100000",
            "status": "ACTIVE",
        }
        data.update(extra)
        return data

    def test_contract_ending_before_start_is_refused(self):
        resp = self.client.post(
            "/api/contracting/contracts/",
            self._payload(start_date="2027-02-01", end_date="2027-01-01"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("end_date", resp.data)

    def test_contract_with_ordered_dates_is_accepted(self):
        resp = self.client.post(
            "/api/contracting/contracts/",
            self._payload(start_date="2027-01-01", end_date="2027-06-30"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_patch_end_date_before_stored_start_is_refused(self):
        created = self.client.post(
            "/api/contracting/contracts/",
            self._payload(start_date="2027-01-01", end_date="2027-06-30"),
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"/api/contracting/contracts/{created.data['id']}/",
            {"end_date": "2026-12-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("end_date", resp.data)
