"""تاريخ قيد الرصيد الافتتاحي للعميل والمورّد (2026-12-18).

البند المتوسط في مراجعة أحمد: قيد الافتتاحي كان يُرحَّل دائمًا بتاريخ اليوم،
فتقع أرصدة سنة ماضية في سنة الإدخال. الاختبار يثبت قبول التاريخ الصريح،
ورفض التاريخ المستقبلي، وبقاء اليوم افتراضيًا عند عدم إرسال تاريخ.
"""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class OpeningBalanceDateTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة افتتاحي", currency_code="EGP", country="EG")
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="opening-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        self.company = company
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _opening_entry(self, source_type):
        return JournalEntry.objects.filter(company=self.company, source_type=source_type).order_by("-id").first()

    def test_customer_opening_uses_given_date(self):
        opening_date = timezone.localdate() - timedelta(days=1)
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "عميل افتتاحي", "opening_balance": "5000.00", "opening_date": str(opening_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = self._opening_entry("customer_opening")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.entry_date, opening_date)

    def test_supplier_opening_uses_given_date(self):
        opening_date = timezone.localdate() - timedelta(days=2)
        resp = self.client.post(
            "/api/partners/suppliers/",
            {"name": "مورد افتتاحي", "opening_balance": "3000.00", "opening_date": str(opening_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = self._opening_entry("supplier_opening")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.entry_date, opening_date)

    def test_future_opening_date_rejected(self):
        resp = self.client.post(
            "/api/partners/customers/",
            {
                "name": "عميل مستقبلي",
                "opening_balance": "1000.00",
                "opening_date": str(timezone.localdate() + timedelta(days=5)),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIsNone(self._opening_entry("customer_opening"))

    def test_without_date_falls_back_to_today(self):
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "عميل بلا تاريخ", "opening_balance": "700.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = self._opening_entry("customer_opening")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.entry_date, timezone.localdate())
