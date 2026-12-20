"""M-049 (متوسط): حزمة تأمينات ٢٠٢٦ منتهية بعد نهاية السنة.

أرقام التأمينات في الحزمة أرقام سنة ٢٠٢٦ وحدها، وكانت تُستخدم بعد ٣١ ديسمبر
بلا أي إشارة: دورة يناير ٢٠٢٧ تُحتسب بأرقام السنة السابقة ويخرج كشف المرتب
بلا تفسير. القرار (٢٠ ديسمبر ٢٠٢٦): **الحساب يكمل** — إيقاف الرواتب في أول
يناير حتى نزول حزمة جديدة ضرر أكبر — لكن التنبيه يظهر على شاشة التأمينات
وفي سطر كشف المرتب نفسه.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from hr.models import PayrollRuleSet
from hr.services import insurance_pack_expiry, insurance_pack_status
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class InsurancePackExpiryTests(HrTestBase):
    def test_pack_reports_expiry_after_its_last_day(self):
        status = insurance_pack_expiry(self.company, datetime.date(2027, 1, 5))
        self.assertTrue(status["expired"])
        self.assertEqual(status["valid_until"], datetime.date(2026, 12, 31))
        self.assertIn("منتهية", status["message"])

    def test_pack_not_expired_inside_its_year(self):
        status = insurance_pack_expiry(self.company, datetime.date(2026, 12, 20))
        self.assertFalse(status["expired"])
        self.assertEqual(status["message"], "")

    def test_status_exposes_expiry_alongside_version_staleness(self):
        status = insurance_pack_status(self.company)
        self.assertIn("expired", status)
        self.assertIn("expiry_message", status)
        self.assertEqual(status["valid_until"], datetime.date(2026, 12, 31))

    @override_settings(TEST_TODAY=datetime.date(2027, 1, 5))
    def test_ruleset_screen_shows_the_expired_pack(self):
        rule_set = PayrollRuleSet.objects.get(company=self.company)
        status = insurance_pack_status(self.company)
        self.assertTrue(status["expired"])
        # لا يظهر كقواعد قديمة (النسخة مطابقة) — التنبيه من الانتهاء وحده.
        self.assertFalse(status["stale"])

        resp = self.client.get(f"/api/hr/payroll-rule-sets/{rule_set.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("منتهية", resp.data["insurance_pack_warning"])

    def test_payroll_still_calculates_and_the_slip_carries_the_note(self):
        self._employee()
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")

        calculated = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(calculated.status_code, 200, calculated.content)
        self.assertEqual(Decimal(calculated.data["earnings"]), Decimal("30000"))

        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        result = resp.data["results"][0]
        # السطر يقول على أي حزمة حُسب، والحساب لم يتوقف.
        self.assertIn("منتهية", result["pack_note"])
        self.assertEqual(Decimal(result["earnings_total"]), Decimal("30000.00"))
