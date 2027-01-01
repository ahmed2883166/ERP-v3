"""مراجعة 2026-12-17 — بند ٤: نقل ملكية الشركة.

الملكية كانت تُكتب مرة عند الإعداد وبلا مسار نقل (والموديولات على المالك
وحده)، فلو ساب المالك الشركة أو ضاع حسابه ما فيش تفعيل موديولات. النقل:
المالك وحده، بكلمة السر، لمدير نشط في نفس الشركة، ومسجّل في التدقيق.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    owner = User.objects.create_user(
        username="owner", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(owner, roles["admin"], company, branch)
    company.owner = owner
    company.save(update_fields=["owner"])
    return company, branch, roles, owner


class OwnerTransferTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles, cls.owner = make_company()
        cls.manager = User.objects.create_user(
            username="manager", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.manager, cls.roles["admin"], cls.company, cls.branch)
        cls.employee = User.objects.create_user(
            username="employee", password="pass1234", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )
        other_company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        cls.outsider = User.objects.create_user(
            username="outsider", password="pass1234", role=User.Role.ADMIN, company=other_company
        )

    def setUp(self):
        self.company.refresh_from_db()
        self.client = APIClient()

    def _transfer(self, user, target, password):
        self.client.force_authenticate(user=user)
        return self.client.post(
            f"/api/core/companies/{self.company.pk}/transfer-ownership/",
            {"user": target.pk, "password": password},
            format="json",
        )

    def test_owner_transfers_with_password_and_audit(self):
        response = self._transfer(self.owner, self.manager, "pass1234")
        self.assertEqual(response.status_code, 200, response.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.owner_id, self.manager.pk)
        entry = AuditLog.objects.filter(
            company=self.company, resource_type="company", details__event="company_owner_transfer"
        ).first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details["from_user_id"], self.owner.pk)
        self.assertEqual(entry.details["to_user_id"], self.manager.pk)
        self.assertEqual(entry.details["to_username"], "manager")
        self.assertEqual(entry.user_id, self.owner.pk)

    def test_wrong_password_refused(self):
        response = self._transfer(self.owner, self.manager, "wrong-pass")
        self.assertEqual(response.status_code, 400, response.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.owner_id, self.owner.pk)

    def test_missing_password_refused(self):
        response = self._transfer(self.owner, self.manager, "")
        self.assertEqual(response.status_code, 400, response.content)

    def test_cross_company_transfer_refused(self):
        response = self._transfer(self.owner, self.outsider, "pass1234")
        self.assertEqual(response.status_code, 400, response.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.owner_id, self.owner.pk)

    def test_non_admin_target_refused(self):
        response = self._transfer(self.owner, self.employee, "pass1234")
        self.assertEqual(response.status_code, 400, response.content)

    def test_non_owner_cannot_transfer(self):
        response = self._transfer(self.manager, self.owner, "pass1234")
        self.assertEqual(response.status_code, 403, response.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.owner_id, self.owner.pk)
