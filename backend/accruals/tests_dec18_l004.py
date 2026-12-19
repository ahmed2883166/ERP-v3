"""L-004: حماية الإدارة، عدم التكرار في تسجيل المصروف المقدم، وحدود التحقق.

قبل الإصلاح:
- لوحة الإدارة تسجّل النماذج المالية بلا قيود (`admin.site.register`): تعديل
  صف أو حذفه من الإدارة يكتب في الدفاتر بلا قيد ولا تدقيق ولا حارس فترة.
- تسجيل المصروف المقدم بلا idempotency: ضغطتان على الزر تنشئان مصروفين
  مقدمين وحركتي خزينة، ولا طريقة لتمييز الصف الصحيح.
- `total_amount` في المسلسل بـ`max_digits=18` على عمود `decimal(15,2)`:
  مبلغ أكبر من سعة العمود يمرّ التحقق ويخرج 500 من قاعدة البيانات.
"""

from decimal import Decimal

from django.contrib.admin.sites import AdminSite
from django.test import TestCase
from rest_framework.test import APIClient

from accruals.admin import AccrualAdmin, AmortizationAdmin, PrepaymentAdmin
from accruals.models import Accrual, Amortization, Prepayment
from accounting.services import get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount

URL = "/api/accruals/prepayments/"


class PrepaymentIdempotencyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )

    def _payload(self, **overrides):
        data = {
            "expense_account": get_account(self.company, "6000").pk,
            "treasury_account": self.cash.pk,
            "total_amount": "1200",
            "months": 12,
            "start_month": "2026-01-01",
            "record_date": "2026-01-01",
            "description": "تأمين سنوي",
            "confirm_negative_treasury": True,
        }
        data.update(overrides)
        return data

    def test_same_key_returns_the_same_prepayment(self):
        first = self.client.post(URL, self._payload(idempotency_key="prep-1"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(URL, self._payload(idempotency_key="prep-1"), format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 1)

    def test_different_keys_create_two_prepayments(self):
        self.client.post(URL, self._payload(idempotency_key="prep-a"), format="json")
        second = self.client.post(URL, self._payload(idempotency_key="prep-b"), format="json")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 2)

    def test_no_key_still_creates(self):
        first = self.client.post(URL, self._payload(), format="json")
        second = self.client.post(URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)

    def test_amount_beyond_column_capacity_is_a_validation_error(self):
        resp = self.client.post(URL, self._payload(total_amount="9999999999999999.99"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 0)

    def test_amount_within_capacity_passes(self):
        resp = self.client.post(URL, self._payload(total_amount="9999999999999.99"), format="json")
        self.assertIn(resp.status_code, (201,), resp.content)
        self.assertEqual(Prepayment.objects.get(company=self.company).total_amount, Decimal("9999999999999.99"))

    def test_race_on_the_same_key_returns_the_winner(self):
        """سباق: الطلب الثاني يصطدم بالقيد الفريد فيعيد السجل الناجح لا 500."""
        from unittest.mock import patch

        from django.db import IntegrityError

        from accruals.services import record_prepayment

        def lose_the_race(view, company, data, treasury_account, branch, request, key):
            # الخصم أنشأ الصف بنفس المفتاح قبيل لحظة، ثم اصطدمنا بالقيد.
            record_prepayment(
                company=company,
                expense_account=data["expense_account"],
                total_amount=data["total_amount"],
                months=data["months"],
                start_month=data["start_month"],
                description=data.get("description") or "",
                treasury_account=treasury_account,
                record_date=data.get("record_date"),
                created_by=request.user,
                branch=branch,
                idempotency_key=key,
            )
            raise IntegrityError("duplicate key value violates unique constraint")

        with patch("accruals.views.PrepaymentViewSet._record", autospec=True, side_effect=lose_the_race):
            resp = self.client.post(URL, self._payload(idempotency_key="prep-race"), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Prepayment.objects.filter(company=self.company, idempotency_key="prep-race").count(), 1)


class AccrualAdminIsReadOnlyTests(TestCase):
    def setUp(self):
        self.site = AdminSite()

    def test_financial_admin_cannot_add_change_or_delete(self):
        for model, admin_class in (
            (Accrual, AccrualAdmin),
            (Prepayment, PrepaymentAdmin),
            (Amortization, AmortizationAdmin),
        ):
            admin = admin_class(model, self.site)
            self.assertFalse(admin.has_add_permission(request=None), model.__name__)
            self.assertFalse(admin.has_change_permission(request=None), model.__name__)
            self.assertFalse(admin.has_delete_permission(request=None), model.__name__)

    def test_admin_can_still_view_with_only_change_permission(self):
        """has_change=False لا يسدّ العرض: من يملك change يرى القوائم كما كان."""
        from django.contrib.auth.models import Permission
        from django.test import RequestFactory

        from core.models import User

        admin = PrepaymentAdmin(Prepayment, self.site)
        user = User.objects.create_user(username="admin-viewer", password="x", is_staff=True)
        perm = Permission.objects.get(codename="change_prepayment")
        user.user_permissions.add(perm)
        request = RequestFactory().get("/admin/accruals/prepayment/")
        request.user = User.objects.get(pk=user.pk)
        self.assertTrue(admin.has_view_permission(request))
        self.assertFalse(admin.has_change_permission(request))
