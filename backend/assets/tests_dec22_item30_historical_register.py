"""بند ٣٠ (تقرير المطعم ٦ سنوات) — مطابقة سجل الأصول التاريخية تنكسر بعد
استبعادات لاحقة.

العيب: تقرير السجل والمطابقة يقرآن **حالة الأصل اليوم** لا حالته في تاريخ
المطابقة. أصل استُبعد في فبراير كان يخرج من سجل ٣١ يناير وإجمالياته،
والأستاذ في ٣١ يناير ما زال يحمله — فيظهر فرق تكلفة ومجمع وهمي.

الإصلاح: الانتماء بتاريخ الاستبعاد (`disposed_as_of(day)`) لا بحالة الصف.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from assets.services import register_reconciliation, register_report
from assets.tests import AssetsTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class HistoricalRegisterAfterLaterDisposalTests(AssetsTestBase):
    def test_a_register_at_an_earlier_date_still_counts_a_later_disposed_asset(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        self._run(2027, 1)
        disposed = self.client.post(
            f"/api/assets/assets/{data['id']}/dispose/?company={self.company.id}",
            {"disposal_date": "2027-02-25", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(disposed.status_code, 200, disposed.content)

        # تاريخ قبل الاستبعاد: الأصل كان في الدفتر والسجل يومها.
        as_of = datetime.date(2027, 1, 31)
        report = register_report(self.company, as_of=as_of)
        self.assertEqual(Decimal(report["totals"]["cost"]), Decimal("120000"))
        self.assertEqual(Decimal(report["totals"]["accumulated"]), Decimal("10000"))

        reconciliation = register_reconciliation(self.company, as_of=as_of)
        self.assertTrue(reconciliation["matches"], reconciliation["totals"])
        self.assertEqual(Decimal(reconciliation["totals"]["cost_difference"]), Decimal("0"))
        self.assertEqual(Decimal(reconciliation["totals"]["accumulated_difference"]), Decimal("0"))

    def test_a_register_at_a_date_after_the_disposal_excludes_it(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        self._run(2027, 1)
        disposed = self.client.post(
            f"/api/assets/assets/{data['id']}/dispose/?company={self.company.id}",
            {"disposal_date": "2027-02-25", "proceeds": "0"},
            format="json",
        )
        self.assertEqual(disposed.status_code, 200, disposed.content)

        # بعد الاستبعاد: الأصل خرج من الدفتر ومن السجل معًا — الفرق صفر.
        reconciliation = register_reconciliation(self.company, as_of=datetime.date(2027, 3, 31))
        self.assertTrue(reconciliation["matches"], reconciliation["totals"])
