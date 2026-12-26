"""قائمة ردود المتبقي من الدفعات المقدمة (مقاولات) — كانت 500.

`ContractAdvanceRefundViewSet` يرث `CompanyScopedMixin` الذي يفلتر بـ`company`
و`BranchScopedMixin` الذي يفلتر بـ`branch` (وقد ضُبط فرعه `advance__branch`).
نموذج `ContractAdvanceRefund` لا يحمل شركة ولا فرعًا: الشركة على
`advance__company` والفرع على `advance__branch`. فطلب
`GET /api/contracting/contract-advance-refunds/` كان يقع
`FieldError: Cannot resolve keyword 'company'` ويرجع 500، فلا تظهر ردود
المتبقي في أي شاشة ولا يُفتح مستند رد بالمعرّف.

الاختبار: القائمة ٢٠٠ بعنصر الرد، وعزل الشركة الأخرى (قائمة فارغة + ٤٠٤ للتفاصيل).
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles

from . import tests_dec20_advance_refund as refund_base
from .services import create_contract_advance, refund_contract_advance

YEAR = 2026
TODAY = datetime.date(YEAR, 12, 19)


def _other_company():
    """شركة ثانية بمستخدم مدير — بلا اسم مستخدم مكرر (admin محجوز)."""
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "contracting")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="other-admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


@override_settings(TEST_TODAY=TODAY)
class AdvanceRefundListScopeTests(refund_base._Fixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.contract.amount = D("1000000")
        self.contract.end_date = None
        self.contract.save(update_fields=["amount", "end_date"])
        advance = create_contract_advance(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            advance_date=datetime.date(YEAR, 1, 15),
            amount=D("100000"),
            recovery_rate=D("10.00"),
            user=self.approver,
        )
        # منفَّذ 800,000 يسترد 80,000 من المقدمة، فيبقى 20,000 يُرد بمستند.
        self.billing = self._billing(quantity=D("800"), billing_date=datetime.date(YEAR, 6, 30))
        self.refund = refund_contract_advance(
            advance.pk,
            company=self.company,
            refund_date=datetime.date(YEAR, 12, 19),
            treasury_account=self.cash,
            user=self.approver,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.approver)

    @staticmethod
    def _rows(body):
        return body["results"] if isinstance(body, dict) and "results" in body else body

    def test_list_returns_refunds_instead_of_500(self):
        res = self.client.get("/api/contracting/contract-advance-refunds/")

        self.assertEqual(res.status_code, 200, res.content[:500])
        rows = self._rows(res.json())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], self.refund.pk)
        self.assertEqual(D(str(rows[0]["amount"])), D("20000"))
        self.assertEqual(
            self.client.get(f"/api/contracting/contract-advance-refunds/{self.refund.pk}/").status_code, 200
        )

    def test_other_company_sees_no_refunds(self):
        _company, _branch, other_user = _other_company()
        client = APIClient()
        client.force_authenticate(other_user)

        res = client.get("/api/contracting/contract-advance-refunds/")

        self.assertEqual(res.status_code, 200, res.content[:500])
        self.assertEqual(self._rows(res.json()), [])
        self.assertEqual(client.get(f"/api/contracting/contract-advance-refunds/{self.refund.pk}/").status_code, 404)
