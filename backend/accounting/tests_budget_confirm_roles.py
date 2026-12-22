"""بند 19 — مين يعتمد تجاوز الموازنة: مدير الشركة ومدير مالي، لا المحاسب.

قرار أحمد 22/12: «المدير العام فوق الكل، ومش منطقي إنه ما يقدرش يعتمد
تجاوز موازنة في شركته. المحاسب لا.» الحارس كان يشترط `budgets:override`
وحدها، فمدير شركة بدور admin/manager بلا تلك الصلاحية كان يُرفض بـ403.
"""

from django.test import TestCase

from accounting.services import _budget_confirm_authorized
from core.models import User
from core.services import create_company_with_setup
from permissions.models import Role
from permissions.services import assign_role, seed_default_roles


class BudgetConfirmAuthorizationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة اعتماد تجاوز الموازنة")
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.roles = seed_default_roles(cls.company)
        cls.manager_role, _ = Role.objects.get_or_create(
            company=cls.company, code="manager", defaults={"name_ar": "مدير الشركة"}
        )

        def user_with(username, role):
            user = User.objects.create_user(username=username, password="x", company=cls.company, branch=cls.branch)
            assign_role(user, role, cls.company, cls.branch)
            return user

        cls.finance_manager = user_with("fm-budget", cls.roles["finance_manager"])
        cls.company_manager = user_with("mgr-budget", cls.manager_role)
        cls.accountant = user_with("acc-budget", cls.roles["accountant"])

    def test_finance_manager_can_confirm(self):
        self.assertTrue(_budget_confirm_authorized(self.company, self.finance_manager))

    def test_company_manager_can_confirm(self):
        self.assertTrue(_budget_confirm_authorized(self.company, self.company_manager))

    def test_accountant_cannot_confirm(self):
        self.assertFalse(_budget_confirm_authorized(self.company, self.accountant))

    def test_no_actor_cannot_confirm(self):
        self.assertFalse(_budget_confirm_authorized(self.company, None))
