"""fixes24 G5: إعداد الشركة ينبّه أن الاعتماد يحتاج مستخدمًا ثانيًا."""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Company


def _setup(client, company_extra=None):
    company = {"name": "شركة الإعداد", "currency_code": "EGP"}
    company.update(company_extra or {})
    return client.post(
        "/api/setup/",
        {
            "company": company,
            "admin": {"username": "admin", "password": "Pass-1234-x"},
            "activities": ["retail"],
        },
        format="json",
    )


class SetupSelfApprovalGuidanceTests(TestCase):
    def test_default_setup_warns_second_user_needed(self):
        resp = _setup(APIClient())
        self.assertEqual(resp.status_code, 201, resp.content)
        company = Company.objects.get()
        self.assertTrue(company.prevent_self_approval)
        self.assertTrue(resp.data["company"]["prevent_self_approval"])
        self.assertEqual(len(resp.data["warnings"]), 1)
        self.assertIn("مستخدمًا ثانيًا", resp.data["warnings"][0])
        self.assertIn("قبل أول اعتماد", resp.data["warnings"][0])

    def test_setup_can_disable_for_single_accountant(self):
        resp = _setup(APIClient(), {"prevent_self_approval": False})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(Company.objects.get().prevent_self_approval)
        self.assertFalse(resp.data["company"]["prevent_self_approval"])
        self.assertEqual(resp.data["warnings"], [])

    def test_setup_rejects_non_boolean_setting(self):
        resp = _setup(APIClient(), {"prevent_self_approval": "yes"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Company.objects.count(), 0)
