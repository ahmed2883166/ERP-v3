"""حارس تغيير كود/نوع حساب عليه قيود (2140 لا ينقسم ولا يُعاد تصنيفه).

بند ٥١: الكود المستخدم في اختبار الرفض صار 2199 بدل 2145 — 2145 أصبح
حسابًا افتراضيًا («إيرادات مقدمة من المرضى»)، فوجوده صار صحيحًا وكان
الاختبار يقيس فراغ الكود لا سلوك الحارس. الحارس نفسه (رفض تغيير كود
حساب عليه حركة) لم يتغيّر.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal
from accounting.tests import make_company


class AccountCodeKindGuardTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.advance = get_account(self.company, "2140")
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="دفعة مقدمة",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": self.advance, "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
        )
        self.url = f"/api/accounting/accounts/{self.advance.pk}/"

    def test_api_code_change_rejected(self):
        resp = self.client.patch(self.url, {"code": "2199"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.advance.refresh_from_db()
        self.assertEqual(self.advance.code, "2140")
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="2199").exists())

    def test_api_kind_change_rejected(self):
        resp = self.client.patch(self.url, {"kind": "revenue"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.advance.refresh_from_db()
        self.assertEqual(self.advance.kind, ChartOfAccount.Kind.LIABILITY)

    def test_model_save_guard(self):
        self.advance.code = "2199"
        with self.assertRaises(ValidationError):
            self.advance.save()

    def test_name_change_still_allowed(self):
        resp = self.client.patch(self.url, {"name_ar": "دفعات مقدمة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_unused_account_code_and_kind_change_allowed(self):
        unused = ChartOfAccount.objects.create(
            company=self.company, code="2990", name_ar="مؤقت", kind=ChartOfAccount.Kind.LIABILITY
        )
        resp = self.client.patch(
            f"/api/accounting/accounts/{unused.pk}/", {"code": "2991", "kind": "equity"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
