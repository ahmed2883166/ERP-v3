"""الافتراضي الجديد لا يبدّل قيمة الشركة القائمة، ومفتاح الشاشة يحفظها."""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Company, Currency
from core.tests_branch_scoping import make_company


class PostDatedChequeDefaultTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.currency, _ = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري"})

    def test_new_company_defaults_to_posting_enabled(self):
        company = Company.objects.create(name="شركة جديدة", currency=self.currency)

        self.assertTrue(company.post_dated_cheques_enabled)

    def test_existing_company_value_is_not_changed_by_new_default(self):
        existing = Company.objects.create(
            name="شركة قائمة",
            currency=self.currency,
            post_dated_cheques_enabled=False,
        )
        Company.objects.create(name="شركة أحدث", currency=self.currency)

        existing.refresh_from_db()
        self.assertFalse(existing.post_dated_cheques_enabled)

    def test_company_settings_api_saves_the_screen_toggle(self):
        company, _branch, admin = make_company()
        client = APIClient()
        client.force_authenticate(user=admin)

        response = client.patch(
            f"/api/core/companies/{company.pk}/",
            {"post_dated_cheques_enabled": False},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        company.refresh_from_db()
        self.assertFalse(company.post_dated_cheques_enabled)
