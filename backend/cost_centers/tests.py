"""اختبارات مراكز التكلفة: CRUD + إسنادها لسطور القيود."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account, post_journal
from core.services import create_company_with_setup
from cost_centers.models import CostCenter
from purchasing.tests import make_company


class CostCenterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_crud_and_duplicate_code(self):
        resp = self.client.post(
            "/api/cost_centers/cost-centers/",
            {"company": self.company.id, "code": "CC-1", "name": "إدارة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        center_id = resp.data["id"]
        # كود مكرر في الشركة نفسها — مرفوض.
        resp = self.client.post(
            "/api/cost_centers/cost-centers/",
            {"company": self.company.id, "code": "CC-1", "name": "مكرر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get(f"/api/cost_centers/cost-centers/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 1)
        resp = self.client.delete(f"/api/cost_centers/cost-centers/{center_id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(CostCenter.objects.filter(pk=center_id).exists())

    def test_cost_center_on_journal_line_via_service(self):
        center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        entry = post_journal(
            company=self.company,
            entry_date="2026-12-04",
            description="مصروف",
            lines=[
                {
                    "account": get_account(self.company, "6000"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                    "cost_center": center,
                },
                {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )
        line = JournalLine.objects.get(entry=entry, account__code="6000")
        self.assertEqual(line.cost_center, center)
        # سطر بلا مركز يبقى بلا مركز.
        other = JournalLine.objects.get(entry=entry, account__code="1000")
        self.assertIsNone(other.cost_center)

    def test_cost_center_on_journal_line_via_api(self):
        center = CostCenter.objects.create(company=self.company, code="CC-A", name="إدارة")
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "confirm_negative_treasury": True,
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": center.id,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        line = [l for l in resp.data["lines"] if l["account_code"] == "6000"][0]
        self.assertEqual(line["cost_center"], center.id)
        self.assertEqual(line["cost_center_code"], "CC-A")

    def test_unknown_or_foreign_cost_center_rejected(self):
        # معرّف غير موجود.
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": 99999,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        # مركز من شركة أخرى.
        other_company = create_company_with_setup(name="شركة أخرى")
        foreign = CostCenter.objects.create(company=other_company, code="CC-X", name="أجنبي")
        resp = self.client.post(
            "/api/accounting/journals/",
            {
                "company": self.company.id,
                "entry_date": "2026-12-04",
                "description": "مصروف",
                "lines": [
                    {
                        "account": get_account(self.company, "6000").id,
                        "debit": "100",
                        "credit": "0",
                        "cost_center": foreign.id,
                    },
                    {"account": get_account(self.company, "1000").id, "debit": "0", "credit": "100"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
