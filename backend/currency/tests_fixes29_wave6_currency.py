"""fixes29 wave6 — currency: تحقق سعر الصرف في الـAPI، فحص السعر المخزَّن
في الخدمة، وكتابة/عكس إعادة التقييم تحت نطاق الشركة كلها."""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.services import create_company_with_setup, get_or_create_currency
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

from .models import ExchangeRate
from .services import resolve_rate_for_invoice

RATES_URL = "/api/currency/rates/"


def _setup_company():
    company = create_company_with_setup(name="شركة العملات", currency_code="EGP", country="EG")
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="fx_admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def _branch_limited(company, branch, username):
    role = Role.objects.create(company=company, code=f"fx_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="currency"):
        if permission.action == "branch_all":
            continue
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(user, role, company, branch)
    return user


class ExchangeRateValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = _setup_company()
        self.usd = get_or_create_currency("USD")
        self.today = datetime.date.today()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _post(self, rate):
        return self.client.post(
            RATES_URL, {"currency": self.usd.pk, "rate_date": str(self.today), "rate": rate}, format="json"
        )

    def test_zero_rate_is_rejected_with_400(self):
        resp = self._post("0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("rate", resp.json())

    def test_negative_rate_is_rejected_with_400(self):
        resp = self._post("-5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(ExchangeRate.objects.filter(company=self.company, currency=self.usd).exists())

    def test_duplicate_currency_and_date_is_400_not_500(self):
        first = self._post("48.50")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._post("49.00")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("rate_date", second.json())
        self.assertEqual(ExchangeRate.objects.filter(company=self.company, currency=self.usd).count(), 1)

    def test_stored_non_positive_rate_is_refused_by_the_service(self):
        with patch("currency.services.get_rate_for_date", return_value=Decimal("0")):
            with self.assertRaises(ValueError) as ctx:
                resolve_rate_for_invoice(self.company, self.usd, self.today)
        self.assertIn("أكبر من صفر", str(ctx.exception))


class ExchangeRateCompanyWideWriteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = _setup_company()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.usd = get_or_create_currency("USD")
        self.limited = _branch_limited(self.company, self.other_branch, "fx_limited")
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_branch_limited_user_cannot_create_a_rate(self):
        resp = self.client.post(
            RATES_URL,
            {"currency": self.usd.pk, "rate_date": str(datetime.date.today()), "rate": "48.50"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(ExchangeRate.objects.filter(company=self.company, currency=self.usd).exists())

    def test_branch_limited_user_cannot_reverse_a_revaluation(self):
        # الصف نفسه يحتاج فاتورة حقيقية (قيد «فاتورة واحدة» في القاعدة)،
        # والحارس المطلوب اختباره يقف قبل الخدمة — فيُختبر على صف وهمي.
        from types import SimpleNamespace

        from .views import InvoiceRevaluationViewSet

        stub = SimpleNamespace(company=self.company, pk=999)
        with patch.object(InvoiceRevaluationViewSet, "get_object", return_value=stub):
            resp = self.client.post("/api/currency/invoice-revaluations/999/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
