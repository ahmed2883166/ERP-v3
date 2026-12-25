"""ردود العهدة/الدفعة المقدمة معزولة بالفرع (مراجعة ١٩ ديسمبر).

``CustodyAdvanceRefundViewSet`` كان ``CompanyScopedMixin`` بس رغم إن
المستند عليه فرع: قائمة الفرع كانت تعرض ردود فرع آخر بمبالغها وسائقيها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.models import Supplier
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount

from .models import CustodyAdvanceRefund, Driver, DriverCustody


class RefundBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة ردود — عزل")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "logistics")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع الردود التاني")
        self.limited = User.objects.create_user(
            username="refund-branch-user",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, self.roles["accountant"], self.company, self.branch)
        for permission in Permission.objects.filter(module__code="logistics"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)
        self.owner = Supplier.objects.create(company=self.company, name="صاحب عربية ردود")
        self.refunds = {}
        for label, branch in (("own", self.branch), ("other", self.branch2)):
            treasury = TreasuryAccount.objects.create(
                company=self.company,
                branch=branch,
                name=f"خزينة {label}",
                kind="CASH",
                account=get_account(self.company, "1000"),
                opening_balance=Decimal("50000"),
                current_balance=Decimal("50000"),
            )
            driver = Driver.objects.create(company=self.company, branch=branch, name=f"سائق {label}", owner=self.owner)
            custody = DriverCustody.objects.create(
                company=self.company,
                branch=branch,
                driver=driver,
                owner=self.owner,
                amount=Decimal("1000"),
                custody_date=datetime.date(2026, 12, 1),
                treasury_account=treasury,
            )
            self.refunds[label] = CustodyAdvanceRefund.objects.create(
                company=self.company,
                branch=branch,
                kind=CustodyAdvanceRefund.Kind.CUSTODY,
                custody=custody,
                amount=Decimal("200"),
                refund_date=datetime.date(2026, 12, 5),
                treasury_account=treasury,
            )
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def test_only_own_branch_refunds_are_listed(self):
        response = self.client.get("/api/logistics/custody-advance-refunds/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        ids = {row["id"] for row in rows}
        self.assertEqual(ids, {self.refunds["own"].pk})

    def test_other_branch_refund_is_not_retrievable(self):
        response = self.client.get(f"/api/logistics/custody-advance-refunds/{self.refunds['other'].pk}/")

        self.assertEqual(response.status_code, 404)
