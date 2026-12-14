"""التزام نقدي: الإنشاء والدفعة والإلغاء يمرون بمسلسل.

كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو صفري يصل إلى الخدمة،
وحقل مجهول يمرّ صامتًا، والعملة والحساب المستحق بلا تضييق على شركة الطلب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import get_account, seed_default_chart
from cash_commitments.models import CashCommitment
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount


class CommitmentPayloadTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة التزامات")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "cash_commitments")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="commit_admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.payable = get_account(self.company, "2000")
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="الخزينة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.body = {
            "type": "OTHER",
            "title": "التزام اختبار",
            "amount": "1500",
            "currency": self.company.currency_id,
            "due_date": str(datetime.date.today()),
            "payable_account": self.payable.pk,
        }

    def _create(self, **overrides):
        body = dict(self.body)
        body.update(overrides)
        return self.client.post("/api/cash_commitments/commitments/", body, format="json")

    def test_create_with_valid_payload(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        commitment = CashCommitment.objects.get(pk=resp.data["id"])
        self.assertEqual(commitment.amount, Decimal("1500"))

    def test_unknown_field_is_refused(self):
        resp = self._create(bogus_field="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus_field", resp.data)

    def test_non_numeric_amount_is_refused(self):
        resp = self._create(amount="كثير")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_zero_amount_is_refused(self):
        resp = self._create(amount="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_foreign_company_account_is_refused(self):
        other = create_company_with_setup(name="شركة تانية")
        seed_default_chart(other)
        foreign_account = ChartOfAccount.objects.filter(company=other).exclude(pk=self.payable.pk).first()
        resp = self._create(payable_account=foreign_account.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payable_account", resp.data)

    def test_payment_requires_positive_amount(self):
        commitment_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/cash_commitments/commitments/{commitment_id}/pay/",
            {"amount": "0", "treasury_account": self.treasury.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_payment_rejects_unknown_field(self):
        commitment_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/cash_commitments/commitments/{commitment_id}/pay/",
            {"amount": "100", "treasury_account": self.treasury.pk, "bogus": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_cancel_rejects_unknown_field(self):
        """الإلغاء مسلسل لا يتجاهل حقولًا مجهولة بدل إسقاطها بصمت."""
        commitment_id = self._create().data["id"]
        resp = self.client.post(
            f"/api/cash_commitments/commitments/{commitment_id}/cancel/",
            {"reason": "تأجيل", "amount": "100"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)
