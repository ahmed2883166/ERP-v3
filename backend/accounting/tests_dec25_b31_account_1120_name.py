"""ب31 (بند ٤٧): اسم حساب 1120 حيادي في الدليل الافتراضي.

الربط الافتراضي لأوراق القبض على 1125 اتصلح قبل كده، وبقي الاسم: الحساب
1120 موجود في دليل كل شركة (تجزئة ومطعم وخارجي كذلك) واسمه «ذمم شركات
التأمين» — اسم نشاط التأمين على حساب مشترك. الاسم هنا حيادي، ومطالبات
التأمين تُقيَّد عليه كما هي.
"""

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup


class Account1120NameTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة بلا تأمين")
        seed_default_chart(self.company)

    def test_default_name_is_neutral(self):
        account = ChartOfAccount.objects.get(company=self.company, code="1120")
        self.assertEqual(account.name_ar, "مدينون متنوعون (مطالبات)")
        self.assertNotIn("التأمين", account.name_ar)

    def test_the_account_still_exists_and_is_an_asset(self):
        account = get_account(self.company, "1120")
        self.assertEqual(account.kind, ChartOfAccount.Kind.ASSET)
