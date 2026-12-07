"""fixes15: إنتاج وحدات الإنتاج لا يدخل فترة إهلاك مرحّلة بصمت."""

import datetime
from decimal import Decimal

from django.test import TestCase

from assets import tests_methods
from assets.models import AssetComponent, AssetDepreciationRun, AssetProduction
from assets.services import record_production, run_monthly_depreciation


class ProductionPostedPeriodTests(TestCase):
    setUp = tests_methods.AssetMethodsTests.setUp
    _asset = tests_methods.AssetMethodsTests._asset

    def test_january_zero_run_refuses_january_production(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION", total_units=Decimal("100000"))

        run_monthly_depreciation(self.company, 2026, 1, user=self.user)

        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("0"))
        self.assertEqual(
            AssetDepreciationRun.objects.filter(asset=asset, component__isnull=True).count(),
            1,
        )
        with self.assertRaisesRegex(ValueError, "فترة إهلاك مرحّلة"):
            record_production(
                asset,
                units=Decimal("1000"),
                production_date=datetime.date(2026, 1, 15),
                user=self.user,
            )
        self.assertEqual(AssetProduction.objects.filter(asset=asset).count(), 0)

        # الإنتاج بعد آخر فترة مرحّلة ما زال مقبولًا ويُهلَك في فبراير.
        record_production(
            asset,
            units=Decimal("500"),
            production_date=datetime.date(2026, 2, 10),
            user=self.user,
        )
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("600"))

    def test_multiple_posted_months_refuse_production_inside_them(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION", total_units=Decimal("100000"))
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)

        self.assertEqual(AssetDepreciationRun.objects.filter(asset=asset).count(), 3)
        with self.assertRaisesRegex(ValueError, "فترة إهلاك مرحّلة"):
            record_production(
                asset,
                units=Decimal("1000"),
                production_date=datetime.date(2026, 2, 15),
                user=self.user,
            )
        self.assertEqual(AssetProduction.objects.filter(asset=asset).count(), 0)

        record_production(
            asset,
            units=Decimal("1000"),
            production_date=datetime.date(2026, 4, 15),
            user=self.user,
        )
        run_monthly_depreciation(self.company, 2026, 4, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("1200"))
        self.assertEqual(AssetDepreciationRun.objects.filter(asset=asset).count(), 4)

    def _component(self, asset, start):
        asset.base_cost = Decimal("60000")
        asset.save(update_fields=["base_cost"])
        return AssetComponent.objects.create(
            asset=asset,
            code="C1",
            name_ar="مكوّن إنتاج",
            original_cost=Decimal("60000"),
            useful_life_months=60,
            depreciation_start_date=start,
            total_units=Decimal("50000"),
        )

    def test_component_production_before_component_start_refused(self):
        asset = self._asset(method="UNITS_OF_PRODUCTION", total_units=Decimal("100000"))
        component = self._component(asset, datetime.date(2026, 2, 1))

        with self.assertRaisesRegex(ValueError, "بداية إهلاك الوحدة المحددة"):
            record_production(
                asset,
                component=component,
                units=Decimal("100"),
                production_date=datetime.date(2026, 1, 15),
                user=self.user,
            )
        self.assertEqual(AssetProduction.objects.filter(asset=asset).count(), 0)

        # الجزء الأساسي بدأ في يناير، فإنتاجه في التاريخ نفسه مقبول.
        record_production(
            asset,
            units=Decimal("100"),
            production_date=datetime.date(2026, 1, 15),
            user=self.user,
        )
        self.assertEqual(AssetProduction.objects.filter(asset=asset, component__isnull=True).count(), 1)

    def test_component_starting_before_main_asset_accepts_its_own_production(self):
        asset = self._asset(
            method="UNITS_OF_PRODUCTION",
            start=datetime.date(2026, 7, 1),
            total_units=Decimal("100000"),
        )
        asset.acquisition_date = datetime.date(2026, 1, 1)
        asset.save(update_fields=["acquisition_date"])
        component = self._component(asset, datetime.date(2026, 4, 1))

        with self.assertRaisesRegex(ValueError, "بداية إهلاك الوحدة المحددة"):
            record_production(
                asset,
                units=Decimal("100"),
                production_date=datetime.date(2026, 4, 15),
                user=self.user,
            )
        production = record_production(
            asset,
            component=component,
            units=Decimal("100"),
            production_date=datetime.date(2026, 4, 15),
            user=self.user,
        )
        self.assertEqual(production.component, component)
