"""بنود الأصول المتبقية من تقرير المراجعة العميقة (٢٦ ديسمبر).

ب٢١: سجل أصول تاريخي يُدخل أصلًا لم يُقتنَ بعد إذا استُبعد لاحقًا.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from assets.services import register_reconciliation
from assets.tests import AssetsTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class HistoricalRegisterBeforeAcquisitionTests(AssetsTestBase):
    """ب٢١: أصل اقتُني بعد تاريخ المطابقة واستُبعد بعدها لا يدخل سجل ذلك التاريخ."""

    def test_an_asset_acquired_and_disposed_later_never_enters_an_earlier_snapshot(self):
        data = self._create_asset(cost="30000", life=60, acquisition_date="2027-01-01")
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        resp = self.client.post(
            f"/api/assets/assets/{data['id']}/dispose/?company={self.company.id}",
            {"disposal_date": "2027-02-01", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        # لقطة ٣١ ديسمبر ٢٠٢٦: الأصل لم يكن موجودًا أصلًا.
        before = register_reconciliation(self.company, as_of=datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(before["totals"]["register_cost"]), Decimal("0"))
        self.assertEqual(Decimal(before["totals"]["ledger_cost"]), Decimal("0"))
        self.assertEqual(Decimal(before["totals"]["cost_difference"]), Decimal("0"))
        self.assertEqual(Decimal(before["totals"]["accumulated_difference"]), Decimal("0"))
        self.assertTrue(before["matches"], before["totals"])

        # ولقطة ٣١ يناير ٢٠٢٧ (بعد الاقتناء وقبل الاستبعاد) تحمله بطرفيها.
        during = register_reconciliation(self.company, as_of=datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(during["totals"]["register_cost"]), Decimal("30000"))
        self.assertEqual(Decimal(during["totals"]["ledger_cost"]), Decimal("30000"))
        self.assertTrue(during["matches"], during["totals"])
