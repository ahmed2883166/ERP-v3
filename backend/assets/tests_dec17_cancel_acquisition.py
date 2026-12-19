"""إلغاء اقتناء نقدي لأصل: عكس حركة الخزينة وقيدها ثم حذف الأصل (بند ٥ من مراجعة ١٦ ديسمبر).

قبل الإصلاح: الأصل المشترى نقدًا كان بلا مسار إلغاء — عكس حركة الشراء من
شاشة الخزينة يرد النقد ويبقى الأصل مسجلًا بقيمته، وإعادة اقتنائه مرفوضة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, reverse_journal, seed_default_chart
from accounting.models import JournalEntry
from assets.models import Asset, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    cancel_asset_acquisition,
    dispose_asset,
    next_asset_code,
    resolve_asset_accounts,
    reverse_disposal,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((line.debit - line.credit for line in lines), Decimal("0"))


class CancelAssetAcquisitionTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        if timezone.localdate().year != 2026:
            create_fiscal_year(self.company, timezone.localdate().year)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        # مفيش حساب افتراضي في الكود: الفئة تربط حساباتها الخمسة هنا.
        for field, code in (
            ("asset_account", "1400"),
            ("accumulated_depreciation_account", "1410"),
            ("depreciation_expense_account", "6400"),
            ("disposal_gain_account", "4210"),
            ("disposal_loss_account", "6401"),
        ):
            setattr(self.category, field, get_account(self.company, code))
        self.category.save()

    def _acquired_asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_cancel_restores_cash_and_marks_the_asset_cancelled(self):
        asset = self._acquired_asset()
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("380000.00"))

        cancel_asset_acquisition(asset, user=self.user)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500000.00"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("500000.00"))
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.CANCELLED)

    def test_cancelled_asset_stops_depreciating(self):
        asset = self._acquired_asset()
        cancel_asset_acquisition(asset, user=self.user)

        run_monthly_depreciation(self.company, 2026, 2, user=self.user)

        self.assertFalse(
            JournalEntry.objects.filter(
                company=self.company, source_type="asset_depreciation", source_id=str(asset.pk)
            ).exists()
        )

    def test_second_cancel_is_refused(self):
        asset = self._acquired_asset()
        cancel_asset_acquisition(asset, user=self.user)

        with self.assertRaisesMessage(ValueError, "غير نشط"):
            cancel_asset_acquisition(asset, user=self.user)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500000.00"))

    def test_cancel_is_refused_when_a_component_moved(self):
        asset = self._acquired_asset()
        component = AssetComponent.objects.create(
            asset=asset,
            code=f"{asset.code}-1",
            name_ar="مكوّن",
            original_cost=Decimal("20000"),
            useful_life_months=60,
            status=AssetComponent.Status.REPLACED,
        )

        with self.assertRaisesMessage(ValueError, "مستبعد أو مستبدَل"):
            cancel_asset_acquisition(asset, user=self.user)

        self.assertTrue(AssetComponent.objects.filter(pk=component.pk).exists())
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.ACTIVE)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("380000.00"))

    def test_cancel_is_allowed_after_the_depreciation_was_reversed(self):
        """رسالة الرفض تقول «اعكس الإهلاك أولًا» — فبعد العكس لازم يبقى ممكنًا.

        قيد عكس الإهلاك ينسخ source_type/source_id من الأصل، فعدّ كل قيود
        الإهلاك كان يترك الأصل مرفوضًا للأبد.
        """
        asset = self._acquired_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        entry = JournalEntry.objects.get(
            company=self.company,
            source_type="asset_depreciation",
            source_id=str(asset.pk),
            reversal_of__isnull=True,
        )
        reverse_journal(entry, created_by=self.user)

        cancel_asset_acquisition(asset, user=self.user)

        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.CANCELLED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500000.00"))

    def test_cancel_is_allowed_after_the_disposal_was_reversed(self):
        """استبعاد معكوس يبقى في السجل بحالة عكس — ما يقفلش الإلغاء للأبد.

        الاستبعاد في يوم الاقتناء نفسه فلا يُستحق قسط إهلاك جزئي؛ عكس
        الاستبعاد يترك القسط المستحق (لو وُجد) قائمًا عن حق.
        """
        asset = self._acquired_asset()
        disposal = dispose_asset(asset, datetime.date(2026, 2, 1), proceeds=Decimal("0"), user=self.user)
        reverse_disposal(disposal, user=self.user)

        # الاستبعاد المعكوس ما بقاش حاجزًا: الحارس اللي بيقف هو الإهلاك
        # الجزئي المستحق حتى تاريخ الاستبعاد، لا «للأصل استبعاد مسجل».
        with self.assertRaisesMessage(ValueError, "صُرف إهلاك"):
            cancel_asset_acquisition(asset, user=self.user)

        for entry in JournalEntry.objects.filter(
            company=self.company,
            source_type="asset_depreciation",
            source_id=str(asset.pk),
            status=JournalEntry.Status.POSTED,
            reversal_of__isnull=True,
        ):
            reverse_journal(entry, created_by=self.user)

        cancel_asset_acquisition(asset, user=self.user)

        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.CANCELLED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500000.00"))

    def test_cancel_is_refused_after_depreciation_was_posted(self):
        asset = self._acquired_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)

        with self.assertRaisesMessage(ValueError, "صُرف إهلاك"):
            cancel_asset_acquisition(asset, user=self.user)

        self.assertTrue(Asset.objects.filter(pk=asset.pk).exists())
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("380000.00"))

    def test_endpoint_cancels_the_acquisition(self):
        asset = self._acquired_asset()
        client = APIClient()
        client.force_authenticate(user=self.user)

        resp = client.post(f"/api/assets/assets/{asset.pk}/cancel-acquisition/", {}, format="json")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["status"], Asset.Status.CANCELLED)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.CANCELLED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("500000.00"))
