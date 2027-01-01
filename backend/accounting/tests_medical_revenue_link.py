"""إيراد الخدمات الطبية (4310) وإيراد الباقات المنتهية (4315) من الربط.

مسار القطاع الطبي كان يستدعي 4310 ويُنشئه في دليل الشركة، وحساب الباقات
المنتهية كان يُنشأ ويُربط صامتًا. الشركة هنا بدليل مختلف (4310←9411،
4315←9415) والربط على الحسابين.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import (
    accounting_settings,
    expired_package_revenue_account,
    medical_revenue_account,
    seed_default_chart,
)
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules

RENAME = {"4310": "9411", "4315": "9415"}
FIELDS = {"medical_revenue_account": "9411", "expired_package_revenue_account": "9415"}


class MedicalRevenueLinkTests(TestCase):
    def _company(self, link=True):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        # حسابات القطاع الطبي (4310/4315) تُبذر عند تفعيل النشاط.
        activate_core_modules(company)
        activate_activity(company, "medical")
        for old, new in RENAME.items():
            # 4315 ليس في دليل البلد — يُنشأ عند أول باقة تنتهي كما يفعل القطاع الطبي.
            ChartOfAccount.objects.get_or_create(
                company=company,
                code=old,
                defaults={"name_ar": f"حساب {old}", "kind": ChartOfAccount.Kind.REVENUE},
            )
            ChartOfAccount.objects.filter(company=company, code=old).update(code=new)
        if link:
            row = accounting_settings(company)
            for field, code in FIELDS.items():
                setattr(row, field, ChartOfAccount.objects.get(company=company, code=code))
            row.save(update_fields=list(FIELDS))
        else:
            accounting_settings(company).__class__.objects.filter(company=company).update(
                **{field: None for field in FIELDS}
            )
        return company

    def test_linked_accounts_win_over_default_codes(self):
        company = self._company()
        self.assertEqual(medical_revenue_account(company).code, "9411")
        self.assertEqual(expired_package_revenue_account(company).code, "9415")

    def test_medical_accounts_map_uses_the_link(self):
        from medical.services import _accounts

        company = self._company()
        self.assertEqual(_accounts(company)["revenue"].code, "9411")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="4310").exists())

    def test_unlinked_company_is_refused_and_nothing_is_created(self):
        company = self._company(link=False)
        with self.assertRaises(ValueError):
            medical_revenue_account(company)
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="4310").exists())

    def test_chart_seed_links_both_by_default(self):
        company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(company)
        # حسابات القطاع الطبي (4310/4315) تُبذر عند تفعيل النشاط.
        activate_core_modules(company)
        activate_activity(company, "medical")
        self.assertEqual(medical_revenue_account(company).code, "4310")
        self.assertEqual(expired_package_revenue_account(company).code, "4315")
