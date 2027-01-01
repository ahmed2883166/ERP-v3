"""الأعمار الموحدة بقت المالك الوحيد لأعمار الذمم (٢٧/١٢).

شاشتا «أعمار الذمم المدينة» و«أعمار الذمم الدائنة» اتشالوا، والقاعدة اللي
اتفق عليها أحمد: مفيش تقرير يتشال قبل ما يتأكد إن محتواه لسه موجود.
الاختبار ده بيثبت إن جانبي «أعمار موحدة» بيطلّعوا نفس صفوف الدالتين
المستقلتين بالقرش (نفس الشريك ونفس الشرائح ونفس الصافي)، وإن فلتر
الأرصدة الصفرية اللي كان في شاشة الدائنة بيتنقل للجانب نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from reports.services import ap_aging, ar_aging, unified_aging

MONEY_KEYS = ("current", "1_30", "31_60", "61_90", "over_90", "total", "advances", "net_total", "overdue")


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _rows(rows, name_key, id_key):
    return {row[name_key]: {key: Decimal(str(row.get(key) or "0")) for key in MONEY_KEYS} for row in rows}


class UnifiedAgingAbsorbsAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.as_of = datetime.date.today()
        opening_day = self.as_of - datetime.timedelta(days=45)
        create_customer_with_opening(
            company=self.company,
            name="عميل افتتاحي",
            opening_balance=Decimal("1500"),
            opening_date=opening_day,
        )
        create_supplier_with_opening(
            company=self.company,
            name="مورد افتتاحي",
            opening_balance=Decimal("900"),
            opening_date=opening_day,
        )

    def test_unified_ar_side_matches_ar_aging_rows(self):
        """جانب العملاء في الموحدة = صفوف ar_aging نفسها."""
        ar = ar_aging(self.company, self.as_of)
        unified = unified_aging(self.company, self.as_of)
        ar_side = next(side for side in unified["sides"] if side["key"] == "ar")
        self.assertEqual(
            _rows(ar_side["rows"], "partner_name", "partner_id"), _rows(ar["customers"], "customer_name", "customer_id")
        )
        self.assertEqual(Decimal(str(ar_side["total"])), Decimal(str(ar["total"])))

    def test_unified_ap_side_matches_ap_aging_rows(self):
        """جانب الموردين في الموحدة = صفوف ap_aging نفسها."""
        ap = ap_aging(self.company, self.as_of)
        unified = unified_aging(self.company, self.as_of)
        ap_side = next(side for side in unified["sides"] if side["key"] == "ap")
        self.assertEqual(
            _rows(ap_side["rows"], "partner_name", "partner_id"), _rows(ap["suppliers"], "supplier_name", "supplier_id")
        )
        self.assertEqual(Decimal(str(ap_side["total"])), Decimal(str(ap["total"])))

    def test_include_zero_reaches_the_supplier_side(self):
        """فلتر «إظهار الأرصدة الصفرية» بيوصل لجانب الموردين كما كان في شاشته."""
        ap_zero = ap_aging(self.company, self.as_of, include_zero=True)
        unified_zero = unified_aging(self.company, self.as_of, include_zero=True)
        ap_side = next(side for side in unified_zero["sides"] if side["key"] == "ap")
        self.assertEqual(
            _rows(ap_side["rows"], "partner_name", "partner_id"),
            _rows(ap_zero["suppliers"], "supplier_name", "supplier_id"),
        )
        # والصفوف الصفرية معلّمة صراحةً حتى تقول الشاشة «رصيد صفر».
        for row in ap_side["rows"]:
            self.assertIn("zero_balance", row)
