"""قيد نقل الأصل بين الفروع يظهر من الشاشة — وبلا استعلام لكل صف.

حركة النقل تُرحّل قيد `asset_branch_transfer` بمصدره (لا بمفتاح على الحركة)،
فالحقلان يُقرآن من annotation فى الـqueryset. ولو الحقلان اتعرفوا فى
الـserializer ومااتحطّوش فى `Meta.fields` بيرجع الـendpoint 500 عند بناء
الـserializer — التست الأول بيقفل الباب ده.
"""

import datetime
from decimal import Decimal

from accounting.models import ChartOfAccount, JournalEntry
from assets.models import Asset, AssetCategory, AssetMovement
from assets.serializers import AssetMovementSerializer
from assets.views import AssetMovementViewSet
from core.tests_branch_scoping import make_company
from django.test import TestCase


class AssetMovementJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.account, _ = ChartOfAccount.objects.get_or_create(
            company=self.company, code="1590", defaults={"name_ar": "مجمع إهلاك", "kind": "asset"}
        )

    def _movement(self, number="MV-1"):
        category = AssetCategory.objects.create(company=self.company, code=f"C-{number}", name_ar=f"فئة {number}")
        accounts = {
            f.name: self.account
            for f in Asset._meta.get_fields()
            if f.name.endswith("_account") and getattr(f, "many_to_one", False)
        }
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=f"A-{number}",
            name_ar=f"أصل {number}",
            acquisition_date=datetime.date.today(),
            depreciation_start_date=datetime.date.today(),
            original_cost=Decimal("1000"),
            useful_life_months=60,
            **accounts,
        )
        return AssetMovement.objects.create(
            company=self.company,
            asset=asset,
            document_number=number,
            movement_date=datetime.date.today(),
            from_branch=self.branch,
            to_branch=self.branch,
            status="COMPLETED",
        )

    def _journal(self, movement, number):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="نقل أصل",
            status=JournalEntry.Status.POSTED,
            source_type="asset_branch_transfer",
            source_id=str(movement.pk),
            number=number,
        )

    def test_serializer_fields_are_all_declared_in_meta(self):
        fields = AssetMovementSerializer().fields
        self.assertIn("journal_entry", fields)
        self.assertIn("journal_number", fields)

    def test_movement_exposes_its_transfer_journal(self):
        movement = self._movement()
        entry = self._journal(movement, "JV-9500")

        data = AssetMovementSerializer(list(AssetMovementViewSet.queryset.filter(pk=movement.pk)), many=True).data

        self.assertEqual(data[0]["journal_entry"], entry.pk)
        self.assertEqual(data[0]["journal_number"], "JV-9500")

    def test_list_queries_do_not_grow_with_rows(self):
        for index in range(3):
            movement = self._movement(f"MV-{index}")
            self._journal(movement, f"JV-96{index:02d}")

        ids = list(AssetMovement.objects.filter(company=self.company).values_list("pk", flat=True))
        with self.assertNumQueries(1):
            rows = AssetMovementSerializer(list(AssetMovementViewSet.queryset.filter(pk__in=ids)), many=True).data
        self.assertEqual(len(rows), 3)
