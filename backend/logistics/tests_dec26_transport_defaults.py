"""بند «الربط المجمع» ٢: تفعيل نشاط النقل يربط حسابات البوليصة افتراضيًا.

شركة جديدة تُفعّل نشاط «نقل بضائع» ثم تُسجّل أول بوليصة: التسليم كان يُرفض
بـ«اربط حساب تكلفة النقل» ولا طريق في الواجهة يربطه قبل التسجيل، فالمالك
يتوقف عند أول بوليصة. التفعيل الآن يربط حسابات مسار التسليم الأربعة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import (
    accounting_settings,
    effective_journal_lines,
    get_account,
    seed_default_chart,
)
from core.models import User
from core.services import create_company_with_setup
from hr.models import Employee
from modules.services import activate_activity, activate_core_modules, activate_module
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles


class TransportDefaultsOnActivationTests(TestCase):
    """لا ربط يدوي هنا عمدًا: التفعيل وحده هو ما يُختبر."""

    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة نقل جديدة")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "logistics")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.admin, cls.roles["admin"], cls.company, cls.branch)
        cls.today = datetime.date.today()

    def test_activation_binds_waybill_delivery_accounts(self):
        settings_row = accounting_settings(self.company)
        self.assertEqual(getattr(settings_row.transport_cost_account, "code", None), "6100")
        self.assertEqual(getattr(settings_row.unbilled_revenue_account, "code", None), "4010")
        self.assertEqual(getattr(settings_row.unbilled_receivable_account, "code", None), "1230")
        self.assertEqual(getattr(settings_row.owner_payable_account, "code", None), "2000")

    def test_activation_does_not_overwrite_manual_binding(self):
        settings_row = accounting_settings(self.company)
        manual = get_account(self.company, "6110")
        settings_row.transport_cost_account = manual
        settings_row.save(update_fields=["transport_cost_account", "updated_at"])
        activate_activity(self.company, "logistics")
        settings_row.refresh_from_db()
        self.assertEqual(settings_row.transport_cost_account_id, manual.pk)

    def test_module_activation_alone_also_binds_accounts(self):
        # مسار شاشة الوحدات: تفعيل موديول النقل وحده، بلا تفعيل النشاط.
        company = create_company_with_setup(name="شركة نقل بموديول")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_module(company, "logistics")
        settings_row = accounting_settings(company)
        self.assertEqual(getattr(settings_row.transport_cost_account, "code", None), "6100")
        self.assertEqual(getattr(settings_row.owner_payable_account, "code", None), "2000")

    def test_first_waybill_delivers_without_manual_linking(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        shipper = Customer.objects.create(company=self.company, name="عميل الشحن")
        owner = Supplier.objects.create(company=self.company, name="صاحب عربية")
        delegate = Employee.objects.create(
            company=self.company,
            code="DEL-1",
            full_name_ar="مندوب الشركة",
            branch=self.branch,
            hire_date=self.today,
            status="active",
        )
        resp = client.post(
            "/api/logistics/shipper-profiles/",
            {"customer": shipper.pk, "delegate": delegate.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = client.post(
            "/api/logistics/vehicles/",
            {"owner": owner.pk, "branch": self.branch.pk, "plate_number": "س ص ع 456", "vehicle_type": "تريلا"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        vehicle = resp.data
        resp = client.post(
            "/api/logistics/drivers/",
            {"owner": owner.pk, "vehicle": vehicle["id"], "branch": self.branch.pk, "name": "سائق"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        driver = resp.data
        resp = client.post(
            "/api/logistics/waybills/",
            {
                "branch": self.branch.pk,
                "shipper": shipper.pk,
                "owner": owner.pk,
                "vehicle": vehicle["id"],
                "driver": driver["id"],
                "origin": "القاهرة",
                "destination": "الإسكندرية",
                "pickup_date": str(self.today),
                "cargo_description": "بضاعة عامة",
                "pieces": "10",
                "weight": "5000",
                "owner_price": "9000",
                "client_price": "10000",
                "pricing_mode": "SPREAD",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        waybill_id = resp.data["id"]
        for action in ("confirm", "start-transit"):
            resp = client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = client.post(f"/api/logistics/waybills/{waybill_id}/deliver/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DELIVERED")
        # تكلفة النقل رُحّلت على الحساب المربوط بالتفعيل: ٩٠٠٠ مدين.
        cost_lines = effective_journal_lines(self.company).filter(account__code="6100")
        self.assertEqual(sum((line.debit for line in cost_lines), Decimal("0")), Decimal("9000.00"))
