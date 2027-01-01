"""لا كشف لوجود مستندات شركة أخرى بفرق الردود.

القاعدة: أي مستند مقصور على شركة يرد «غير موجود» لمستخدم شركة أخرى،
بنفس الرد الذي يردّه للمستند غير الموجود أصلًا. الردود التي تفرّق بين
«مش موجود» و«بتاع شركة تانية» (200 بدفتر فارغ، أو 403 «يخص شركة أخرى»)
تكفي للاستدلال على وجود المستند.

- دفتر مخزون بمخزن شركة أخرى كان يرد 200 بدفتر فارغ مقابل 404 لمخزن
  غير موجود.
- إصدار جداول ضريبية لشركة أخرى كان يرد 403 «يخص شركة أخرى» مقابل 404
  لغير الموجود.
- حساب خزينة شركة أخرى كان يُقرأ بمعرّفه في مسارات الصرف والتسوية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import seed_default_chart
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import TaxTable, TaxTableVersion
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class NoExistenceDisclosureTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="disclosure-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        # شركة أخرى بمخزنها وإصدارها الضريبي وحساب خزينتها.
        self.other_company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.other_company)
        activate_core_modules(self.other_company)
        self.other_branch = self.other_company.branches.filter(is_main=True).first()
        self.other_warehouse = Warehouse.objects.create(
            company=self.other_company, branch=self.other_branch, name="مخزن الشركة الأخرى"
        )
        self.other_account = TreasuryAccount.objects.create(
            company=self.other_company,
            branch=self.other_branch,
            name="خزينة الشركة الأخرى",
            account=ChartOfAccount.objects.filter(company=self.other_company, code__startswith="1").first()
            or ChartOfAccount.objects.filter(company=self.other_company).first(),
        )
        self.table, _ = TaxTable.objects.get_or_create(
            code="EG-TEST-DISC", defaults={"country": "EG", "name_ar": "جدول اختبار"}
        )
        self.other_version = TaxTableVersion.objects.create(
            company=self.other_company,
            tax_table=self.table,
            valid_from=datetime.date(2026, 1, 1),
            annual_personal_exemption=Decimal("20000"),
            bracket_groups=[],
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_other_company_warehouse_is_not_found_not_empty(self):
        resp = self.client.get(f"/api/reports/stock-ledger/?warehouse={self.other_warehouse.pk}")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_other_company_tax_version_is_not_found_not_forbidden(self):
        resp = self.client.patch(
            f"/api/hr/tax-settings/{self.other_version.pk}/", {"valid_to": "2026-12-31"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertIn("غير موجود", str(resp.data.get("detail", "")))

    def test_other_company_treasury_account_is_not_found(self):
        from hr.views import _scoped_treasury_account

        with self.assertRaises(DRFValidationError) as ctx:
            _scoped_treasury_account(self.company, self.other_account.pk)
        self.assertIn("حساب الخزينة غير موجود", str(ctx.exception.detail))
