"""شاشة تسويات غرامة التأخير (٢٨ ديسمبر ٢٠٢٦).

العملية كانت موجودة في الخادم (`settle_late_penalty` + مسار API) ومفيش
شاشة، فكانت الغرامة التي تجاوزت قيمة المستخلصات تتسوّى بالكود فقط.
التست بيثبت: البند ظاهر في قائمة موديول المقاولات، والـAPI بيرجّع رقم
القيد (اللي الشاشة بتفتحه)، والعكس متاح من نفس المسار.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import ContractPenaltySettlement
from .module_meta import MODULE_META
from .services import settle_late_penalty
from .tests_dec20_late_penalty import DELIVERY, TODAY, YEAR, _Fixtures


@override_settings(TEST_TODAY=TODAY)
class PenaltySettlementScreenTests(_Fixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        # غرامة تأخير مستحقة: ٩١ يومًا × 0.5% على مليون، بسقف 10%.
        self.contract.amount = D("1000000")
        self.contract.end_date = datetime.date(YEAR, 6, 30)
        self.contract.actual_delivery_date = DELIVERY
        self.contract.late_penalty_rate = D("0.50")
        self.contract.late_penalty_cap_pct = D("10.00")
        self.contract.save(
            update_fields=[
                "amount",
                "end_date",
                "actual_delivery_date",
                "late_penalty_rate",
                "late_penalty_cap_pct",
            ]
        )

    def test_menu_item_exists(self):
        keys = {menu["key"]: menu for menu in MODULE_META["menus"]}
        self.assertIn("penalty-settlements", keys)
        self.assertEqual(keys["penalty-settlements"]["path"], "/contracting/penalty-settlements")
        self.assertTrue(keys["penalty-settlements"]["label_ar"])

    def _settlement(self):
        self.contract.amount = D("1000000")
        self.contract.save(update_fields=["amount"])
        self._billing("40", datetime.date(YEAR, 12, 1))
        return settle_late_penalty(
            company=self.company,
            contract=self.contract,
            settlement_date=datetime.date(YEAR, 12, 5),
            user=self.approver,
        )

    def test_api_returns_journal_number(self):
        settlement = self._settlement()
        self.assertIsNotNone(settlement.journal_entry_id)
        resp = self.api.get(f"/api/contracting/contract-penalty-settlements/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        row = next(r for r in rows if r["id"] == settlement.pk)
        self.assertEqual(row["journal_entry"], settlement.journal_entry_id)
        self.assertEqual(row["journal_number"], settlement.journal_entry.number)
        self.assertEqual(row["status"], "POSTED")

    def test_reverse_from_the_same_screen_path(self):
        settlement = self._settlement()
        resp = self.api.post(
            f"/api/contracting/contract-penalty-settlements/{settlement.pk}/reverse/", {}, format="json"
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, ContractPenaltySettlement.Status.REVERSED)
        self.assertIsNotNone(settlement.journal_entry_id)
