"""بند 40 — دورا «كاشير» و«موظف طبي» يُبذران بصلاحيات عمل يومي فقط.

قبل الإصلاح كانت الأدوار المبذورة admin/accountant/finance_manager/hr/
sales/viewer فقط، فكان كل عميل مطعم أو عيادة يبني دوره التشغيلي يدويًا.
"""

import datetime

from django.test import TestCase

from core.services import create_company_with_setup
from permissions.services import seed_default_roles


class OperationalDefaultRolesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=f"شركة أدوار التشغيل {datetime.datetime.now():%H%M%S%f}")
        cls.roles = seed_default_roles(cls.company)

    def _granted(self, code):
        return {
            (row.permission.module.code, row.permission.action)
            for row in self.roles[code].role_permissions.select_related("permission__module")
        }

    def test_cashier_role_exists_with_daily_work_permissions(self):
        self.assertIn("cashier", self.roles)
        granted = self._granted("cashier")
        for pair in (("retail", "view"), ("retail", "create"), ("retail", "post"), ("treasury", "create")):
            with self.subTest(pair=pair):
                self.assertIn(pair, granted)

    def test_cashier_cannot_reverse_delete_or_read_financials(self):
        granted = self._granted("cashier")
        for pair in (
            ("retail", "reverse"),
            ("retail", "delete"),
            ("reports", "view"),
            ("hr", "view_payroll"),
            ("accounting", "post"),
        ):
            with self.subTest(pair=pair):
                self.assertNotIn(pair, granted)

    def test_medical_staff_role_exists_with_clinical_permissions(self):
        self.assertIn("medical_staff", self.roles)
        granted = self._granted("medical_staff")
        for pair in (("medical", "view"), ("medical", "create"), ("medical", "edit"), ("medical", "post")):
            with self.subTest(pair=pair):
                self.assertIn(pair, granted)

    def test_medical_staff_has_no_financial_or_reversal_permissions(self):
        granted = self._granted("medical_staff")
        for pair in (("medical", "reverse"), ("medical", "delete"), ("accounting", "post"), ("hr", "view_payroll")):
            with self.subTest(pair=pair):
                self.assertNotIn(pair, granted)
