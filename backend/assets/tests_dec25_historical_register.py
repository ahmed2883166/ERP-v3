import datetime
from decimal import Decimal

from django.test import override_settings

from assets.services import register_reconciliation
from assets.tests import AssetsTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class HistoricalRegisterSkipsAssetsNotYetAcquiredTests(AssetsTestBase):
    def test_an_asset_acquired_after_the_matching_date_is_not_in_the_register(self):
        earlier = self._create_asset(cost="120000", life=12, acquisition_date="2027-01-01")
        self._fund(self.cash)
        self._acquire_cash(earlier["id"])
        self._run(2027, 1)

        # أصل اقتُنِي في فبراير: لم يكن في الأستاذ يوم ٣١ يناير، فلا يدخل سجله.
        later = self._create_asset(cost="72000", life=12, acquisition_date="2027-02-15")
        self._acquire_cash(later["id"])

        reconciliation = register_reconciliation(self.company, as_of=datetime.date(2027, 1, 31))
        self.assertEqual(Decimal(reconciliation["totals"]["register_cost"]), Decimal("120000"))
        self.assertEqual(Decimal(reconciliation["totals"]["ledger_cost"]), Decimal("120000"))
        self.assertEqual(Decimal(reconciliation["totals"]["cost_difference"]), Decimal("0"))
        self.assertEqual(Decimal(reconciliation["totals"]["accumulated_difference"]), Decimal("0"))
        self.assertTrue(reconciliation["matches"], reconciliation["totals"])

    def test_mid_month_cutoff_excludes_later_acquisition_in_the_same_month(self):
        earlier = self._create_asset(cost="120000", life=12, acquisition_date="2027-01-01")
        self._fund(self.cash)
        self._acquire_cash(earlier["id"])
        later = self._create_asset(cost="72000", life=12, acquisition_date="2027-01-20")
        self._acquire_cash(later["id"])
        self._run(2027, 1)

        result = register_reconciliation(self.company, as_of=datetime.date(2027, 1, 15))
        self.assertEqual(Decimal(result["totals"]["ledger_cost"]), Decimal("120000"))
        self.assertEqual(Decimal(result["totals"]["ledger_accumulated"]), Decimal("0"))
        self.assertTrue(result["matches"], result["totals"])

    def test_after_the_acquisition_both_sides_include_it(self):
        earlier = self._create_asset(cost="120000", life=12, acquisition_date="2027-01-01")
        self._fund(self.cash)
        self._acquire_cash(earlier["id"])
        self._run(2027, 1)
        later = self._create_asset(cost="72000", life=12, acquisition_date="2027-02-15")
        self._acquire_cash(later["id"])
        self._run(2027, 2)

        reconciliation = register_reconciliation(self.company, as_of=datetime.date(2027, 2, 28))
        self.assertEqual(Decimal(reconciliation["totals"]["register_cost"]), Decimal("192000"))
        self.assertTrue(reconciliation["matches"], reconciliation["totals"])
