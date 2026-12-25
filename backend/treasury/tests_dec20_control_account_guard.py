"""بند ٤٨ — حساب رقابي غير نقدي/بنكي لا يُربط بخزينة.

حساب 1100 (ذمم العملاء) أو 1020 (صندوق النثريات) أو 1160 (العهد) دفتر فرعي
لمستنداته؛ ربط خزينة به كان يمرّ من الـAPI فيُرحّل رصيدًا نقديًا وحركات
خزينة على الحساب الرقابي نفسه، فينقسم رصيده بين مسارين ولا يطابق أي منهما.
الحسابان المسموحان هما 1000 و1010 (الصندوق والبنك) لأنهما وجه الخزينة نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, get_or_create_account
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ControlAccountLinkGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = str(datetime.date.today())

    def _create(self, code, kind="CASH"):
        body = {
            "name": f"خزينة {code}",
            "kind": kind,
            "account": get_account(self.company, code).pk,
            "opening_balance": "0",
        }
        return self.client.post("/api/treasury/accounts/", body, format="json")

    def test_receivables_control_account_is_refused(self):
        resp = self._create("1100", kind="BANK")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب رقابي", str(resp.data))

    def test_petty_cash_control_account_is_refused(self):
        # 1020 و1160 لا يبذرهما الدليل الافتراضي: يُنشآن عند أول استخدام.
        get_or_create_account(self.company, "1020")
        resp = self._create("1020")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب رقابي", str(resp.data))

    def test_custody_control_account_is_refused(self):
        get_or_create_account(self.company, "1160")
        resp = self._create("1160", kind="BANK")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب رقابي", str(resp.data))

    def test_cash_and_bank_accounts_are_allowed(self):
        self.assertEqual(self._create("1000").status_code, 201)
        self.assertEqual(self._create("1010", kind="BANK").status_code, 201)

    def test_relinking_an_existing_account_to_a_control_account_is_refused(self):
        created = self._create("1000")
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"/api/treasury/accounts/{created.data['id']}/",
            {"account": get_account(self.company, "1100").pk, "kind": "BANK"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حساب رقابي", str(resp.data))

    def test_direct_orm_creation_is_unchanged(self):
        # الحارس على مسار الـAPI وحده (هو ما كان يسمح بالربط)، لا على
        # إنشاء النموذج المباشر الذي تستخدمه البيانات القائمة.
        account = TreasuryAccount.objects.create(
            company=self.company,
            name="قديمة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(self.company, "1020"),
            opening_balance=Decimal("0"),
        )
        self.assertIsNotNone(account.pk)
