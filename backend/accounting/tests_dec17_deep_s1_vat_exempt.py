"""البند ٤ من قسم ١: إعادة التقييم محجوبة داخل فترة إقرار VAT مقدَّم.

الحارس يستثني مصادر نظامية بطبيعتها لا تغيّر أرقام الإقرار، ومنها
`revaluation` — لكن قيد إعادة تقييم الخزينة/البنك مصدره `fx_revaluation`
فكان يُحجب داخل فترة مقدَّمة رغم أن نيته الإعفاء.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import post_journal
from tax.models import VatReturn
from tax.tests import VatReturnTests


class FxRevaluationInsideSubmittedVatPeriodTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_key=f"{self.today:%Y-%m}",
            period_start=self.month_start,
            period_end=self.month_end,
            status=VatReturn.Status.SUBMITTED,
        )

    def test_fx_revaluation_posts_inside_submitted_period(self):
        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="فروق عملة غير محققة على أرصدة الخزينة",
            lines=[
                {"account": "1010", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4720", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            source_type="fx_revaluation",
            created_by=self.user,
        )
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
