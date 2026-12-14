"""بقايا الخزينة: معاينة العملة الأجنبية والفروق وتأكيد الرصيد السالب.

كانت الـViews تقرأ `request.data` مباشرة في معاينة العملة الأجنبية وترحيل
الفروق غير المحققة وتأكيد الرصيد السالب: مبلغ أو سعر صرف نصي يصل إلى
الخدمة، وتأكيد يُقرأ كنص ("false" كانت تعني تأكيدًا)، وحقول مجهولة تمرّ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryFxTransaction, TreasuryTransaction


class TreasuryLeftoverPayloadTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة خزينة 2")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "treasury")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="treasury_admin2", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.today = str(datetime.date.today())

    def _preview(self, **overrides):
        body = {
            "treasury_account": self.cash.pk,
            "kind": "RECEIPT",
            "currency": self.company.currency_id,
            "amount_fc": "100",
            "exchange_rate": "50",
            "transaction_date": self.today,
        }
        body.update(overrides)
        return self.client.post("/api/treasury/fx-transactions/preview/", body, format="json")

    def test_preview_rejects_non_numeric_amount(self):
        resp = self._preview(amount_fc="كثير")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount_fc", resp.data)

    def test_preview_rejects_unknown_field(self):
        resp = self._preview(bogus="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_preview_with_valid_payload(self):
        resp = self._preview()
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_fx_post_rejects_non_boolean_confirmation(self):
        fx = TreasuryFxTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            currency_id=self.company.currency_id,
            amount_fc=Decimal("100"),
            exchange_rate=Decimal("50"),
            base_amount=Decimal("5000"),
            transaction_date=datetime.date.today(),
            counterpart_account=get_account(self.company, "1990"),
            created_by=self.user,
        )
        resp = self.client.post(
            f"/api/treasury/fx-transactions/{fx.pk}/post/",
            {"confirm_negative_treasury": "ربما"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("confirm_negative_treasury", resp.data)

    def test_post_unrealized_rejects_unknown_field(self):
        resp = self.client.post(
            "/api/treasury/fx-transactions/post-unrealized/",
            {"as_of": self.today, "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_post_unrealized_accepts_empty_date(self):
        resp = self.client.post(
            "/api/treasury/fx-transactions/post-unrealized/",
            {"as_of": ""},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
