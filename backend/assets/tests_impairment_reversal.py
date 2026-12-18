"""اختبارات عكس اضمحلال الأصول: السقف الافتراضي، قيد الدخل، الإلغاء."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from assets.models import Asset, AssetCategory, AssetComponent, AssetImpairmentReversal
from assets.services import (
    acquire_asset_cash,
    create_impairment_reversal,
    next_asset_code,
    post_impairment_reversal,
    record_impairment,
    resolve_asset_accounts,
    reverse_impairment_reversal,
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
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class ImpairmentReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        # قيد إلغاء العكس يتحقق من فترة اليوم (اتفاق reverse_journal).
        if timezone.localdate().year != 2026:
            create_fiscal_year(self.company, timezone.localdate().year)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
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

    def _asset(self, method="STRAIGHT_LINE", component_cost=None, **extra):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        cost = Decimal("120000")
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=cost,
            base_cost=Decimal("0") if component_cost else cost,
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method=method,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
            **extra,
        )
        component = None
        if component_cost:
            component = AssetComponent.objects.create(
                asset=asset,
                code="C1",
                name_ar="مكوّن رئيسي",
                original_cost=Decimal(component_cost),
                salvage_value=Decimal("0"),
                useful_life_months=60,
            )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk), component

    def _impaired_asset(self, impairment="18000", **kwargs):
        asset, component = self._asset(**kwargs)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        record_impairment(
            asset,
            amount=Decimal(impairment),
            event_date=datetime.date(2026, 1, 31),
            user=self.user,
            component=component,
        )
        asset.refresh_from_db()
        return asset, component

    def test_cap_at_hypothetical_and_income_journal(self):
        # اضمحلال كامل بعد شهر: القيمة صفر، فلا إهلاك فعلي بعدها، لكن
        # الافتراضية حتى يونيو = 120000 − 6×2000 = 108000. القابلة
        # للاسترداد أعلى منها، فيُقصّ العكس عند 108000 لا 118000.
        asset, _ = self._impaired_asset(impairment="118000")
        self.assertEqual(asset.net_book_value, Decimal("0"))
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("130000"),
            event_date=datetime.date(2026, 6, 30),
            user=self.user,
        )
        self.assertEqual(draft.status, AssetImpairmentReversal.Status.DRAFT)
        self.assertEqual(draft.carrying_amount_before, Decimal("0"))
        self.assertEqual(draft.hypothetical_book_value, Decimal("108000"))
        self.assertEqual(draft.reversal_amount, Decimal("108000"))
        self.assertTrue(draft.is_capped)
        # المسودة لا قيد لها ولا تغيّر السجل.
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("0"))
        # تمويل الإعداد قبض بلا مقابل → «قبض غير مصنّف» 2190 التزامًا (M-015)،
        # وليس إيرادًا ولا 1990 «إيداعات» بعد الآن.
        self.assertEqual(gl_balance(self.company, "2190"), Decimal("-500000"))
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("0"))

        posted = post_impairment_reversal(draft, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(posted.status, AssetImpairmentReversal.Status.POSTED)
        self.assertEqual(asset.net_book_value, Decimal("108000"))
        self.assertLess(asset.net_book_value, posted.recoverable_value)
        # قيد الدخل: مدين مجمع الإهلاك / دائن إيرادات أخرى 4200.
        lines = {line.account.code: line for line in posted.journal_entry.lines.all()}
        self.assertEqual(lines["1410"].debit, Decimal("108000"))
        self.assertEqual(lines["4200"].credit, Decimal("108000"))
        self.assertEqual(posted.journal_entry.source_type, "asset_impairment_reversal")
        # أرصدة دفتر الأستاذ تطابق السجل: المجمع 2000+118000−108000.
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-12000"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("12000"))
        # 4200 = دخل العكس وحده؛ التمويل على 2190 «قبض غير مصنّف».
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("-108000"))
        self.assertEqual(gl_balance(self.company, "2190"), Decimal("-500000"))
        with self.assertRaises(ValueError):
            post_impairment_reversal(posted, user=self.user)

    def test_partial_reversal_to_recoverable_value(self):
        # يناير: إهلاك 2000 + اضمحلال 18000 ← 100000. عكس آخر فبراير
        # بقابلة للاسترداد 110000: قسط فبراير على الأساس المعدَّل
        # 100000/59 = 1694.92 أولًا (قبل العكس 98305.08، افتراضية
        # 116000) فيُعكس 11694.92 فقط وتصبح القيمة 110000.
        asset, _ = self._impaired_asset()
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("110000"),
            event_date=datetime.date(2026, 2, 28),
            user=self.user,
        )
        self.assertEqual(draft.carrying_amount_before, Decimal("98305.08"))
        self.assertEqual(draft.hypothetical_book_value, Decimal("116000"))
        self.assertEqual(draft.reversal_amount, Decimal("11694.92"))
        self.assertFalse(draft.is_capped)
        post_impairment_reversal(draft, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("110000"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-10000"))
        # 4200 = دخل العكس وحده؛ التمويل على 2190 «قبض غير مصنّف».
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("-11694.92"))
        self.assertEqual(gl_balance(self.company, "2190"), Decimal("-500000"))
        # مصروف الإهلاك: قسطا يناير وفبراير + الاضمحلال.
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("21694.92"))

    def test_declining_balance_hypothetical_includes_extra_depreciation(self):
        # متناقص: يناير 4000 ثم اضمحلال 16000 ← 100000. قسط فبراير
        # الفعلي 3333.33، لكن الافتراضي بلا اضمحلال 3866.67، فالافتراضية
        # 112133.33 والعكس المسقوف 15466.66 لا كامل الاضمحلال.
        asset, _ = self._impaired_asset(impairment="16000", method="DECLINING_BALANCE", declining_rate=Decimal("200"))
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("200000"),
            event_date=datetime.date(2026, 2, 28),
            user=self.user,
        )
        self.assertEqual(draft.carrying_amount_before, Decimal("96666.67"))
        self.assertEqual(draft.hypothetical_book_value, Decimal("112133.33"))
        self.assertEqual(draft.reversal_amount, Decimal("15466.66"))
        post_impairment_reversal(draft, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("112133.33"))

    def test_no_impairment_or_no_uplift_refused(self):
        asset, _ = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        with self.assertRaises(ValueError):
            create_impairment_reversal(
                asset,
                recoverable_value=Decimal("130000"),
                event_date=datetime.date(2026, 2, 28),
                user=self.user,
            )
        asset, _ = self._impaired_asset()
        # قابلة للاسترداد لا تتجاوز القيمة قبل العكس (98305.08 آخر فبراير).
        with self.assertRaises(ValueError):
            create_impairment_reversal(
                asset,
                recoverable_value=Decimal("90000"),
                event_date=datetime.date(2026, 2, 28),
                user=self.user,
            )

    def test_reverse_undoes_posted_reversal_with_reversing_journal(self):
        asset, _ = self._impaired_asset()
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("110000"),
            event_date=datetime.date(2026, 2, 28),
            user=self.user,
        )
        posted = post_impairment_reversal(draft, user=self.user)
        reversed_doc = reverse_impairment_reversal(posted, user=self.user, reversal_date=datetime.date(2026, 3, 1))
        asset.refresh_from_db()
        self.assertEqual(reversed_doc.status, AssetImpairmentReversal.Status.REVERSED)
        self.assertEqual(asset.net_book_value, Decimal("98305.08"))
        # تمويل الإعداد قبض بلا مقابل → «قبض غير مصنّف» 2190 التزامًا (M-015)،
        # وليس إيرادًا ولا 1990 «إيداعات» بعد الآن.
        self.assertEqual(gl_balance(self.company, "2190"), Decimal("-500000"))
        self.assertEqual(gl_balance(self.company, "4200"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-21694.92"))
        # الأثر محفوظ: قيد الإلغاء مربوط بالأصلي والأصلي معكوس لا محذوف.
        self.assertEqual(reversed_doc.reversal_journal.reversal_of_id, posted.journal_entry_id)
        posted.journal_entry.refresh_from_db()
        self.assertEqual(posted.journal_entry.status, "REVERSED")
        with self.assertRaises(ValueError):
            reverse_impairment_reversal(reversed_doc, user=self.user)

    def test_reverse_refused_after_later_depreciation(self):
        asset, _ = self._impaired_asset()
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("110000"),
            event_date=datetime.date(2026, 2, 28),
            user=self.user,
        )
        posted = post_impairment_reversal(draft, user=self.user)
        run_monthly_depreciation(self.company, 2026, 3, user=self.user)
        with self.assertRaises(ValueError):
            reverse_impairment_reversal(posted, user=self.user, reversal_date=datetime.date(2026, 4, 1))

    def test_component_unit_reversal(self):
        asset, component = self._impaired_asset(component_cost="120000")
        self.assertEqual(asset.net_book_value, Decimal("100000"))
        draft = create_impairment_reversal(
            asset,
            recoverable_value=Decimal("110000"),
            event_date=datetime.date(2026, 2, 28),
            user=self.user,
            component=component,
        )
        self.assertEqual(draft.reversal_amount, Decimal("11694.92"))
        post_impairment_reversal(draft, user=self.user)
        asset.refresh_from_db()
        component.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("110000"))
        self.assertEqual(component.net_book_value, Decimal("110000"))

    def test_api_create_post_reverse(self):
        asset, _ = self._impaired_asset()
        resp = self.client.post(
            "/api/assets/impairment-reversals/",
            {
                "asset": asset.id,
                "recoverable_value": "130000",
                "event_date": "2026-02-28",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(Decimal(resp.data["hypothetical_book_value"]), Decimal("116000"))
        self.assertEqual(Decimal(resp.data["reversal_amount"]), Decimal("17694.92"))
        self.assertTrue(resp.data["is_capped"])
        reversal_id = resp.data["id"]

        resp = self.client.post(f"/api/assets/impairment-reversals/{reversal_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertTrue(resp.data["journal_number"])
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("116000"))

        resp = self.client.get(f"/api/assets/impairment-reversals/?company={self.company.id}&asset={asset.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)

        resp = self.client.post(
            f"/api/assets/impairment-reversals/{reversal_id}/reverse/",
            {"reversal_date": "2026-03-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertTrue(resp.data["reversal_journal_number"])
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("98305.08"))
