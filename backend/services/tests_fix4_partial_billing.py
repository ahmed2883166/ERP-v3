"""خدمي 12 (دفعة 4): فوترة جزئية بسقف متبقٍ، لا إيراد شهر كامل من أوله.

عقد شهري 3,100: جزء حتى منتصف الشهر الماضي ثم المتبقي حتى آخره —
المجموع 3,100 بالقرش مهما كان عدد أيام الشهر، وتكرار نفس الجزء
أو جزء مستقبلي مرفوضان صراحة.
"""

import calendar
import datetime
from decimal import Decimal

from .tests import ServicesBase


class PartialBillingTests(ServicesBase):
    def _last_month(self):
        first_this = self.today.replace(day=1)
        last_end = first_this - datetime.timedelta(days=1)
        return last_end.replace(day=1), last_end

    def _contract(self):
        start, _end = self._last_month()
        contract = self.make_contract(
            title="اشتراك جزئي",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(start),
        )
        self.activate_contract(contract["id"])
        return contract

    def _generate(self, contract_id, period, through=None):
        payload = {"period": str(period)}
        if through is not None:
            payload["through_date"] = str(through)
        return self.client.post(f"/api/services/contracts/{contract_id}/generate-cycle/", payload, format="json")

    def test_partial_then_remainder_sums_to_full_month(self):
        contract = self._contract()
        start, end = self._last_month()
        mid = start + datetime.timedelta(days=14)  # حتى يوم 15

        resp = self._generate(contract["id"], start, through=mid)
        self.assertEqual(resp.status_code, 201, resp.content)
        first = resp.data
        days = calendar.monthrange(start.year, start.month)[1]
        expected_first = (Decimal("3100") * Decimal(15) / Decimal(days)).quantize(Decimal("0.01"))
        self.assertEqual(Decimal(first["amount"]), expected_first)
        self.assertTrue(first["is_partial"])
        self.assertEqual(Decimal(first["month_amount"]), Decimal("3100.00"))
        self.assertEqual(Decimal(first["remaining_amount"]), Decimal("3100.00") - expected_first)
        self.assertEqual(first["period_end"], str(mid))

        resp = self._generate(contract["id"], start, through=end)
        self.assertEqual(resp.status_code, 201, resp.content)
        second = resp.data
        self.assertEqual(Decimal(first["amount"]) + Decimal(second["amount"]), Decimal("3100.00"))
        self.assertEqual(Decimal(second["remaining_amount"]), Decimal("0.00"))
        self.assertEqual(second["period_start"], str(mid + datetime.timedelta(days=1)))

    def test_repeating_billed_part_is_rejected(self):
        contract = self._contract()
        start, _end = self._last_month()
        mid = start + datetime.timedelta(days=14)
        self.assertEqual(self._generate(contract["id"], start, through=mid).status_code, 201)
        resp = self._generate(contract["id"], start, through=mid)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مفوترة أصلًا", str(resp.data))

    def test_future_partial_is_rejected(self):
        contract = self.make_contract(
            title="اشتراك حالي",
            billing_mode="MONTHLY",
            price="3100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        future = self.today + datetime.timedelta(days=5)
        # إن عبر المستقبل حدود الشهر فالرفض لخروجه عن الفترة — أيًّا كان
        # السبب لا تُفوتر أيام لم تنقضِ.
        resp = self._generate(contract["id"], self.today, through=future)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_full_month_without_through_date_unchanged(self):
        contract = self._contract()
        start, _end = self._last_month()
        resp = self._generate(contract["id"], start)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["amount"]), Decimal("3100.00"))
        self.assertFalse(resp.data["is_partial"])
        # توليد ثانٍ بلا through_date يعيد القائمة كما كان (لا متبقي تلقائي).
        resp2 = self._generate(contract["id"], start)
        self.assertEqual(resp2.status_code, 200, resp2.content)
        self.assertEqual(resp2.data["id"], resp.data["id"])
