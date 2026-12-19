"""بند ١٨: تحويل متعدد البنود يفرز قيد فروق لكل بند بنفس مصدر المستند.

الفرق يُقيَّد بـ`source_id` = «نوع:مصدر:الصنف»، فبندان لنفس الصنف في
مستند واحد كانا ينتجان قيدين بنفس المعرّف — فيتخطى `reverse_cost_variance_journals`
أحدهما ويفلت فرقه بلا عكس. الحل: معرّف مميّز (لاحقة ‎#2‎) مع بقاء
بادئة المستند كما هي حتى لا يتكسر عكس التحويل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from core.services import create_fiscal_year
from retail.costing import _post_cost_variance_journal, reverse_cost_variance_journals
from retail.models import Product
from retail.tests import make_company


class CostVarianceSourceIdTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف فرق",
            sku="CV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
        )

    def _variance(self, amount, source_id="WT-9"):
        return _post_cost_variance_journal(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal(amount),
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            source_type="warehouse_transfer",
            source_id=source_id,
            created_by=self.user,
            entry_date=self.today,
        )

    def test_two_lines_same_product_get_distinct_source_ids(self):
        first = self._variance("50")
        second = self._variance("30")
        self.assertNotEqual(first.source_id, second.source_id)
        self.assertEqual(first.source_id, f"warehouse_transfer:WT-9:{self.product.pk}")
        self.assertEqual(second.source_id, f"warehouse_transfer:WT-9:{self.product.pk}#2")
        # بادئة المستند واحدة — عكس التحويل يجد الاتنين.
        self.assertTrue(second.source_id.startswith("warehouse_transfer:WT-9:"))

    def test_reversal_reverses_every_line_of_the_document(self):
        self._variance("50")
        self._variance("30")
        created = reverse_cost_variance_journals(
            company=self.company,
            source_type="warehouse_transfer",
            source_id="WT-9",
            created_by=self.user,
            entry_date=self.today,
        )
        # قبل الإصلاح: قيد واحد يُعكس والتاني يفضل بلا عكس.
        self.assertEqual(len(created), 2)
        originals = JournalEntry.objects.filter(company=self.company, source_type="stock_cost_variance")
        self.assertEqual(originals.count(), 2)
        for entry in originals:
            self.assertTrue(
                JournalEntry.objects.filter(
                    company=self.company,
                    source_type="stock_cost_variance_reversal",
                    source_id=entry.source_id,
                ).exists(),
                f"قيد الفرق {entry.source_id} لم يُعكس",
            )

    def test_later_variance_for_the_same_document_is_still_reversed(self):
        """قيد فرق لاحق لنفس المستند لا يُتخطى بحجة أن المعرّف «اتعكس قبل كده»."""
        self._variance("50")
        self._variance("30")
        reverse_cost_variance_journals(
            company=self.company, source_type="warehouse_transfer", source_id="WT-9", created_by=self.user
        )
        third = self._variance("20")
        self.assertNotEqual(third.source_id, f"warehouse_transfer:WT-9:{self.product.pk}")
        created = reverse_cost_variance_journals(
            company=self.company, source_type="warehouse_transfer", source_id="WT-9", created_by=self.user
        )
        # قبل الإصلاح: القيد الثالث يأخذ نفس معرّف الأول فيُتخطى ولا يُعكس.
        self.assertEqual(len(created), 1)

    def test_repeated_reversal_does_not_duplicate(self):
        self._variance("50")
        self._variance("30")
        reverse_cost_variance_journals(
            company=self.company, source_type="warehouse_transfer", source_id="WT-9", created_by=self.user
        )
        again = reverse_cost_variance_journals(
            company=self.company, source_type="warehouse_transfer", source_id="WT-9", created_by=self.user
        )
        self.assertEqual(again, [])
