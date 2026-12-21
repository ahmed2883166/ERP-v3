"""بند ٦٥ — حارس تكرار الترحيل في إعادة تصنيف ادخار ما قبل فصل ٢٣٢٠/٢٣٢١.

الترحيل يقبل صف المعاينة كما هو (المبلغ والاتجاه) حتى يرى المستخدم ما
يُخصم بالحرف. لكن الصف ممكن يوصل تاني: نفس الطلب مرتين، أو صف معاينة قديم
محفوظ عند المستخدم بعد ما حد تاني رحّل. الخدمة كانت ترحّل بلا فحص، فتتكرر
نفس الحركة ويتضاعف الرصيد المنقول بين ٢٣٢٠ و٢٣٢١ رغم أن المستند الأصلي
ما اتغيرش. الحارس هنا: داخل قفل الصاحب، يُعاد حساب المتبقي من المعاينة،
ويُرفض الصف لو المبلغ أكبر من المتبقي أو الاتجاه اتغيّر.
"""

from decimal import Decimal

from accounting.models import JournalEntry
from logistics.services import (
    post_legacy_savings_reclassification,
    preview_legacy_savings_reclassification,
)

from .tests_dec20_item65_legacy_savings import LegacySavingsReclassificationTests


class LegacySavingsReclassificationGuardTests(LegacySavingsReclassificationTests):
    def test_same_previewed_row_cannot_be_posted_twice(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertEqual(Decimal(row["proposed_amount"]), Decimal("300"))
        post_legacy_savings_reclassification(
            self.company, row=row, actor=self.admin, entry_date=self.today, confirmed=True
        )
        # نفس الصف المحفوظ عند المستخدم يُرسل مرة ثانية.
        with self.assertRaises(ValueError):
            post_legacy_savings_reclassification(
                self.company, row=row, actor=self.admin, entry_date=self.today, confirmed=True
            )
        # الرصيد المنقول ٣٠٠ لا ٦٠٠، وقيد واحد فقط.
        self.assertEqual(self._gl("2320"), Decimal("300"))
        self.assertEqual(self._gl("2321"), Decimal("-300"))
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="legacy_savings_reclass").count(), 1
        )

    def test_stale_row_larger_than_what_remains_is_refused(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertEqual(Decimal(row["proposed_amount"]), Decimal("300"))
        # تسوية جديدة تأمينية تُقلّل نسبة الادخار: ٣٠٠/١٣٠٠ ⇒ المتبقي ١٨٧٫٥٠.
        self._modern_settlement("1000", "300")
        fresh = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertLess(Decimal(fresh["proposed_amount"]), Decimal("300"))
        with self.assertRaises(ValueError):
            post_legacy_savings_reclassification(
                self.company, row=row, actor=self.admin, entry_date=self.today, confirmed=True
            )
        self.assertEqual(self._gl("2320"), Decimal("0"))
        self.assertEqual(self._gl("2321"), Decimal("0"))

    def test_row_smaller_than_remaining_is_still_posted_as_previewed(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        # تسوية ادخارية ترفع النسبة: المتبقي يكبر، فالصف القديم صار أصغر منه.
        self._modern_settlement("300", "300")
        fresh = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertGreater(Decimal(fresh["proposed_amount"]), Decimal("300"))
        entry = post_legacy_savings_reclassification(
            self.company, row=row, actor=self.admin, entry_date=self.today, confirmed=True
        )
        # يُرحّل المبلغ الذي رآه المستخدم بالحرف لا المبلغ الجديد.
        self.assertEqual(self._gl("2320"), Decimal("300"))
        self.assertEqual(self._gl("2321"), Decimal("-300"))
        self.assertEqual(entry.source_type, "legacy_savings_reclass")

    def test_direction_from_a_stale_row_is_refused_when_it_flipped(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertEqual(row["direction"], "to_savings")
        flipped = dict(row, direction="to_insurance")
        with self.assertRaises(ValueError):
            post_legacy_savings_reclassification(
                self.company, row=flipped, actor=self.admin, entry_date=self.today, confirmed=True
            )
        self.assertEqual(self._gl("2320"), Decimal("0"))
        self.assertEqual(self._gl("2321"), Decimal("0"))


class LegacySavingsReclassificationGuardApiTests(LegacySavingsReclassificationGuardTests):
    """نفس الحراس من الشاشة: الضغط مرتين على «ترحيل» لا يرحّل مرتين."""

    def _preview(self, **params):
        return self.client.get("/api/logistics/insurance-releases/legacy-savings/preview/", params)

    def test_reclassify_endpoint_refuses_the_same_row_twice(self):
        self._modern_settlement("700", "300")
        row = self._preview().data["rows"][0]
        first = self.client.post(
            "/api/logistics/insurance-releases/legacy-savings/reclassify/",
            {"row": row, "confirmed": True},
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(
            "/api/logistics/insurance-releases/legacy-savings/reclassify/",
            {"row": row, "confirmed": True},
            format="json",
        )
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(self._gl("2320"), Decimal("300"))
        self.assertEqual(self._gl("2321"), Decimal("-300"))
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="legacy_savings_reclass").count(), 1
        )
