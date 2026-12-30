"""بند ١ من ورقة القرار: أعمار الدائنين تخفي ذمة الرصيد الافتتاحي عند تصفية الفرع.

الرصيد الافتتاحي على مستوى الشركة ولا فرع له، فلا يدخل إجمالي فرع (وإلا
تضاعف عند جمع الفروع). المطلوب: يُفصَح عنه صريحًا في جانبه — في تقرير
الدائنين وفي الشاشة الموحدة التي حلت مكانه (٢٧/١٢) — لا أن يختفي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from reports.services import ap_aging, unified_aging
from reports.tests_ap_aging import make_company


class ApAgingBranchOpeningTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورّد افتتاحي", opening_balance=Decimal("3000")
        )

    def _total(self, payload):
        return sum((Decimal(str(row["total"])) for row in payload["suppliers"]), Decimal("0"))

    def test_company_wide_aging_shows_opening(self):
        payload = ap_aging(self.company, self.today)
        self.assertEqual(self._total(payload), Decimal("3000"))
        self.assertIsNone(payload["branchless_opening_excluded"])

    def test_branch_aging_discloses_opening_instead_of_hiding_it(self):
        payload = ap_aging(self.company, self.today, branch=self.branch)
        # لا يدخل إجمالي الفرع: ذلك تضخيم لفرع بذمة شركة.
        self.assertEqual(self._total(payload), Decimal("0"))
        disclosure = payload["branchless_opening_excluded"]
        self.assertIsNotNone(disclosure)
        self.assertEqual(disclosure["count"], 1)
        self.assertEqual(disclosure["total"], "3000.00")
        self.assertIn("مورّدين", disclosure["note_ar"])

    def test_unified_aging_shows_supplier_disclosure_on_its_side(self):
        payload = unified_aging(self.company, self.today, branch=self.branch)
        ap_side = next(side for side in payload["sides"] if side["key"] == "ap")
        disclosure = ap_side.get("branchless_opening_excluded")
        self.assertIsNotNone(disclosure)
        self.assertEqual(disclosure["total"], "3000.00")
        # نفس الإفصاح في تقرير الدائنين المستقل — مصدر واحد للحقيقة.
        self.assertEqual(
            disclosure, ap_aging(self.company, self.today, branch=self.branch)["branchless_opening_excluded"]
        )
