"""MED-M5 (ب): تقرير «أرصدة رقابية بلا تفصيل».

الحساب الرقابي يجب أن يساوي مجموع مستنداته الفرعية. قيد يدوي/افتتاحي على
حساب رقابي بلا مستند يترك ذمة بلا صاحب لا تُحصَّل — وهذا ما جعل 1120
يتيمًا سنوات. التقرير يعرض الفرق لكل حساب، والحسابات بلا دفتر فرعي
معروف تُعرض صريحة كي لا تُقرأ كتطابق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from purchasing.tests import make_company


class ReportBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


class ControlAccountGapsTests(ReportBase):
    def _post(self, code, debit, credit, day=None):
        post_journal(
            company=self.company,
            entry_date=day or datetime.date.today(),
            description="قيد اختبار تقرير رقابي",
            lines=[
                {"account": get_account(self.company, code), "debit": debit, "credit": credit},
                {"account": get_account(self.company, "3100"), "debit": credit, "credit": debit},
            ],
            created_by=self.user,
            branch=self.branch,
        )

    def _report(self):
        resp = self.client.get("/api/reports/control-account-gaps/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_clean_ledger_shows_no_gap(self):
        data = self._report()
        self.assertEqual(data["gap_count"], 0)

    def test_manual_entry_on_control_account_shows_as_gap(self):
        # 1120 مدين 500 بلا أي فاتورة/مطالبة تقابله.
        self._post("1120", Decimal("500"), Decimal("0"))
        data = self._report()
        rows = {r["code"]: r for r in data["rows"]}
        self.assertIn("1120", rows)
        self.assertEqual(Decimal(rows["1120"]["ledger_balance"]), Decimal("500.00"))
        self.assertEqual(Decimal(rows["1120"]["subledger_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(rows["1120"]["difference"]), Decimal("500.00"))
        self.assertEqual(rows["1120"]["status"], "فرق يحتاج تسوية")
        self.assertEqual(data["gap_count"], 1)
        self.assertEqual(Decimal(data["gap_total"]), Decimal("500.00"))

    def test_unmapped_control_account_is_flagged_not_matched(self):
        # 1160 عهد موظفين: مفيش دفتر فرعي محسوب آليًا — يُعرض صريحًا.
        self._post("1160", Decimal("700"), Decimal("0"))
        rows = {r["code"]: r for r in self._report()["rows"]}
        self.assertIn("1160", rows)
        self.assertEqual(rows["1160"]["status"], "بلا دفتر فرعي")
        self.assertIsNone(rows["1160"]["subledger_total"])
