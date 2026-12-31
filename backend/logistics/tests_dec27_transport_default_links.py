"""بند الربط المجمع ٢ (متوسط) — حساب تكلفة النقل غير مربوط افتراضيًا عند التفعيل.

تقرير المراجعة العميقة 2026-12-26 (موديول الربط المجمع، بند ٢): تفعيل نشاط
النقل في شركة جديدة لا يربط `transport_cost_account` (المتوقع 6100)، ولا
يوجد ربط افتراضي في الكود إلا في أمر `seed_screens` والاختبارات. أول تسليم
بوليصة في شركة جديدة يفشل «حساب «تكلفة النقل» غير مربوط لهذه الشركة».

الإصلاح (على نمط `_bind_foreigntrade_defaults`): تفعيل نشاط النقل يربط
حسابات النقل الافتراضية من الدليل المبذور، ويبقى الربط قابلًا للتغيير من
إعدادات المحاسبة.
"""

from django.test import TestCase

from accounting.services import accounting_settings, linked_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class TransportActivityDefaultLinksTests(TestCase):
    def test_activating_transport_links_the_transport_accounts(self):
        company, _branch, _user = make_company()
        activate_activity(company, "logistics")
        row = accounting_settings(company)
        self.assertIsNotNone(row.transport_cost_account, "تكلفة النقل غير مربوطة بعد تفعيل النشاط")
        self.assertEqual(row.transport_cost_account.code, "6100")
        # المسار الذي يفشل فيه أول تسليم بوليصة على شركة جديدة.
        self.assertIsNotNone(linked_account(company, "transport_cost_account"))
        self.assertIsNotNone(row.unbilled_revenue_account)
        self.assertIsNotNone(row.unbilled_receivable_account)
        self.assertIsNotNone(row.owner_payable_account)
        self.assertEqual(row.unbilled_revenue_account.code, "4010")
        self.assertEqual(row.unbilled_receivable_account.code, "1230")
        self.assertEqual(row.owner_payable_account.code, "2000")

    def test_activating_the_logistics_module_alone_links_the_accounts(self):
        """تفعيل الموديول من شاشة الوحدات مسار تفعيل تانٍ غير النشاط."""
        from modules.services import activate_module

        company, _branch, _user = make_company()
        activate_module(company, "logistics")
        row = accounting_settings(company)
        self.assertIsNotNone(row.transport_cost_account, "تفعيل الموديول وحده لم يربط تكلفة النقل")
        self.assertEqual(row.transport_cost_account.code, "6100")

    def test_manual_link_is_not_overwritten_by_activation(self):
        from accounting.services import get_account

        company, _branch, _user = make_company()
        row = accounting_settings(company)
        custom = get_account(company, "6000")
        row.transport_cost_account = custom
        row.save(update_fields=["transport_cost_account"])
        activate_activity(company, "logistics")
        row.refresh_from_db()
        self.assertEqual(row.transport_cost_account_id, custom.pk)
