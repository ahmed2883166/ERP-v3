"""حارس الأرقام المنتهية في post_journal — ٢٢ ديسمبر ٢٠٢٦.

بند منخفض: `Decimal("NaN")` لا يقارن بأصغر ولا بأكبر (كل المقارنات False)،
فكان يمرّ من فحصي «لا سالب» و«لا مدين ودائن معًا» ثم يُفسد مجموع القيد
بدل أن يُرفض برسالة. الحارس نفسه مطبَّق في assets/services.py.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from accounting.tests import make_company


class PostJournalFiniteGuardTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()

    def test_nan_amount_is_rejected_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "أرقامًا منتهية"):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 6, 15),
                description="قيد برقم غير منتهٍ",
                lines=[
                    {"account": "1000", "debit": Decimal("NaN"), "credit": Decimal("0")},
                    {"account": "4000", "debit": Decimal("0"), "credit": Decimal("100")},
                ],
                created_by=self.user,
            )

    def test_infinite_amount_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "أرقامًا منتهية"):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 6, 15),
                description="قيد بما لا نهاية",
                lines=[
                    {"account": "1000", "debit": Decimal("Infinity"), "credit": Decimal("0")},
                    {"account": "4000", "debit": Decimal("0"), "credit": Decimal("100")},
                ],
                created_by=self.user,
            )
