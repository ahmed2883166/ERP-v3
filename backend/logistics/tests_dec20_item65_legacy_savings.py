"""بند ٦٥ — ادخار ما قبل فصل ٢٣٢٠/٢٣٢١ عالق: إعادة تصنيف بمعاينة.

قبل الفصل كان النوعان يُحجزَان ويُصرفان على ٢٣٢٠ واحد، فالجزء الادخاري من
الاحتجازات القديمة قاعد على ٢٣٢٠ و٢٣٢١ فاضي. القرار: قيد إعادة تصنيف، لكن
بلا توزيع تلقائي — المعاينة تحسب المبلغ نسبيًا من تركيب التسويات وتعرضه،
والترحيل بعد تأكيد صريح فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines
from logistics.models import OwnerSettlement, OwnerSettlementLine, Waybill
from logistics.services import (
    post_legacy_savings_reclassification,
    preview_legacy_savings_reclassification,
)
from partners.models import Customer, Supplier
from retail.tests import make_company

from .tests import LogisticsBase


class LegacySavingsReclassificationTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.get(pk=self.owner.pk)
        # وعاء قديم بلا سطور: احتجاز ١٠٠٠ كله على ٢٣٢٠.
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            settlement_date=self.today - datetime.timedelta(days=90),
            withholding_total=Decimal("1000"),
            status=OwnerSettlement.Status.POSTED,
        )

    def _modern_settlement(self, insurance, savings):
        """تسوية حديثة بسطور تحدّد التركيب الحقيقي للنوعين."""
        settlement = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            settlement_date=self.today - datetime.timedelta(days=30),
            withholding_total=Decimal(insurance) + Decimal(savings),
            status=OwnerSettlement.Status.POSTED,
        )
        from logistics.models import OwnerSettlementLine

        route_price = None
        wb_insurance = self._waybill("INSURANCE", route_price)
        wb_savings = self._waybill("SAVINGS", route_price)
        OwnerSettlementLine.objects.create(
            settlement=settlement,
            waybill=wb_insurance,
            entitlement=Decimal(insurance),
            withholding=Decimal(insurance),
        )
        OwnerSettlementLine.objects.create(
            settlement=settlement,
            waybill=wb_savings,
            entitlement=Decimal(savings),
            withholding=Decimal(savings),
        )
        return settlement

    def _waybill(self, withholding_type, _unused=None):
        from logistics.models import Waybill
        from partners.models import Customer

        customer = Customer.objects.filter(company=self.company).first() or Customer.objects.create(
            company=self.company, name="شاحن التركيب"
        )
        return Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=customer,
            owner=self.supplier,
            origin="القاهرة",
            destination="المنصورة",
            pickup_date=self.today - datetime.timedelta(days=60),
            status=Waybill.Status.DELIVERED,
            client_price=Decimal("1000"),
            owner_price=Decimal("900"),
            withholding_type=withholding_type,
        )

    def _gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((r.debit - r.credit for r in rows), Decimal("0"))

    def test_preview_proposes_proportional_savings_share(self):
        # تركيب ٣٠٠ ادخار / ٧٠٠ تأمين ⇒ نسبة الادخار ٠٫٣ من الوعاء القديم ١٠٠٠.
        self._modern_settlement("700", "300")
        preview = preview_legacy_savings_reclassification(self.company, owner=self.supplier)
        row = preview["rows"][0]
        self.assertEqual(Decimal(row["legacy_withheld"]), Decimal("1000"))
        self.assertEqual(Decimal(row["savings_ratio"]), Decimal("0.3"))
        self.assertEqual(Decimal(row["proposed_amount"]), Decimal("300"))
        self.assertEqual(row["direction"], "to_savings")
        # المعاينة لا ترحّل شيئًا.
        self.assertEqual(self._gl("2320"), Decimal("0"))
        self.assertEqual(self._gl("2321"), Decimal("0"))

    def test_preview_without_composition_evidence_proposes_nothing(self):
        preview = preview_legacy_savings_reclassification(self.company, owner=self.supplier)
        row = preview["rows"][0]
        self.assertIsNone(row["savings_ratio"])
        self.assertEqual(Decimal(row["proposed_amount"]), Decimal("0"))
        self.assertEqual(row["direction"], "none")

    def test_posting_requires_explicit_confirmation(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        with self.assertRaises(ValueError):
            post_legacy_savings_reclassification(self.company, row=row, actor=self.admin)

    def test_confirmed_posting_moves_the_amount_and_does_not_repeat(self):
        self._modern_settlement("700", "300")
        row = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        entry = post_legacy_savings_reclassification(
            self.company, row=row, actor=self.admin, entry_date=self.today, confirmed=True
        )
        self.assertEqual(entry.source_type, "legacy_savings_reclass")
        # مدين ٢٣٢٠ / دائن ٢٣٢١ بالمبلغ المعروض بالحرف.
        self.assertEqual(self._gl("2320"), Decimal("300"))
        self.assertEqual(self._gl("2321"), Decimal("-300"))
        # المعاينة بعد الترحيل لا تقترح نفس الحركة مرة أخرى.
        again = preview_legacy_savings_reclassification(self.company, owner=self.supplier)["rows"][0]
        self.assertEqual(Decimal(again["already_reclassified"]), Decimal("300"))
        self.assertEqual(Decimal(again["proposed_amount"]), Decimal("0"))
        self.assertEqual(again["direction"], "none")
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="legacy_savings_reclass").count(), 1
        )


class LegacySavingsReclassificationApiTests(LegacySavingsReclassificationTests):
    """مسارات الـAPI اللي الشاشة هتناديها: معاينة ثم ترحيل بتأكيد صريح."""

    def _preview(self, **params):
        return self.client.get("/api/logistics/insurance-releases/legacy-savings/preview/", params)

    def test_preview_endpoint_returns_rows_without_posting(self):
        self._modern_settlement("700", "300")
        resp = self._preview()
        self.assertEqual(resp.status_code, 200, resp.content)
        row = resp.data["rows"][0]
        self.assertEqual(Decimal(row["proposed_amount"]), Decimal("300"))
        self.assertEqual(row["direction"], "to_savings")
        self.assertEqual(self._gl("2320"), Decimal("0"))

    def test_reclassify_endpoint_refuses_without_explicit_confirmation(self):
        self._modern_settlement("700", "300")
        row = self._preview().data["rows"][0]
        resp = self.client.post(
            "/api/logistics/insurance-releases/legacy-savings/reclassify/",
            {"row": row},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تأكيد", str(resp.content, "utf-8"))
        self.assertEqual(self._gl("2320"), Decimal("0"))

    def test_reclassify_endpoint_posts_the_previewed_amount(self):
        self._modern_settlement("700", "300")
        row = self._preview().data["rows"][0]
        resp = self.client.post(
            "/api/logistics/insurance-releases/legacy-savings/reclassify/",
            {"row": row, "confirmed": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._gl("2320"), Decimal("300"))
        self.assertEqual(self._gl("2321"), Decimal("-300"))

    def test_viewer_can_preview_but_cannot_post(self):
        self._modern_settlement("700", "300")
        row = self._preview().data["rows"][0]
        self.client.force_authenticate(user=self.viewer)
        self.assertEqual(self._preview().status_code, 200)
        resp = self.client.post(
            "/api/logistics/insurance-releases/legacy-savings/reclassify/",
            {"row": row, "confirmed": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)


class PerOwnerReclassificationTests(TestCase):
    """مراجعة خارجية على بند ٦٥: المجموع سليم والتفصيل لكل صاحب ممكن يطلع غلط.

    إعادة التصنيف تُرحَّل **لكل صاحب بمبلغه** — نسبته من تركيب تسوياته هو،
    وقيد مستقل بمصدره (source_id = رقم الصاحب). لو رُحّلت مرة واحدة بنسبة
    الشركة، كل صاحب يشوف رقمًا ليس نصيبه والمجموع يفضل سليمًا.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.supplier_a = Supplier.objects.create(company=self.company, name="صاحب أ")
        self.supplier_b = Supplier.objects.create(company=self.company, name="صاحب ب")

    def _legacy(self, owner, amount):
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            settlement_date=self.today - datetime.timedelta(days=90),
            withholding_total=Decimal(amount),
            status=OwnerSettlement.Status.POSTED,
        )

    def _composition(self, owner, insurance, savings):
        settlement = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            settlement_date=self.today - datetime.timedelta(days=30),
            withholding_total=Decimal(insurance) + Decimal(savings),
            status=OwnerSettlement.Status.POSTED,
        )
        for kind, amount in (("INSURANCE", insurance), ("SAVINGS", savings)):
            waybill = Waybill.objects.create(
                company=self.company,
                branch=self.branch,
                shipper=Customer.objects.create(company=self.company, name=f"شاحن {owner.pk}-{kind}"),
                owner=owner,
                origin="القاهرة",
                destination="المنصورة",
                pickup_date=self.today - datetime.timedelta(days=60),
                status=Waybill.Status.DELIVERED,
                client_price=Decimal("1000"),
                owner_price=Decimal("900"),
                withholding_type=kind,
            )
            OwnerSettlementLine.objects.create(
                settlement=settlement,
                waybill=waybill,
                entitlement=Decimal(amount),
                withholding=Decimal(amount),
            )
        return settlement

    def _gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((r.debit - r.credit for r in rows), Decimal("0"))

    def test_each_owner_gets_its_own_share_not_a_company_ratio(self):
        # أ: وعاء ١٠٠٠ بتركيب ادخار ٣٠٠/تأمين ٧٠٠ ⇒ ٣٠٠
        self._legacy(self.supplier_a, "1000")
        self._composition(self.supplier_a, insurance="700", savings="300")
        # ب: وعاء ٢٠٠٠ بتركيب ادخار ٨٠٠/تأمين ٢٠٠ ⇒ ١٦٠٠
        self._legacy(self.supplier_b, "2000")
        self._composition(self.supplier_b, insurance="200", savings="800")

        preview = preview_legacy_savings_reclassification(self.company)
        by_owner = {row["owner_id"]: row for row in preview["rows"]}
        self.assertEqual(Decimal(by_owner[self.supplier_a.pk]["proposed_amount"]), Decimal("300"))
        self.assertEqual(Decimal(by_owner[self.supplier_b.pk]["proposed_amount"]), Decimal("1600"))

        for row in preview["rows"]:
            post_legacy_savings_reclassification(
                self.company, row=row, actor=self.user, entry_date=self.today, confirmed=True
            )

        # كل صاحب بقيده: نصيبه من ٢٣٢١ هو نسبته هو، لا نسبة الشركة.
        entries = JournalEntry.objects.filter(company=self.company, source_type="legacy_savings_reclass")
        self.assertEqual(entries.count(), 2)
        per_owner = {}
        for entry in entries:
            line = entry.lines.filter(account__code="2321").first()
            per_owner[int(entry.source_id)] = line.credit
        self.assertEqual(per_owner[self.supplier_a.pk], Decimal("300"))
        self.assertEqual(per_owner[self.supplier_b.pk], Decimal("1600"))
        # والمجموع سليم كذلك: ٣٠٠ + ١٦٠٠.
        self.assertEqual(self._gl("2320"), Decimal("1900"))
        self.assertEqual(self._gl("2321"), Decimal("-1900"))
