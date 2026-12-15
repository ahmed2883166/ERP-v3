"""اختبارات fixes12 بند G — عكس استبدال المكوّن.

أصل 100,000 (محرك 60,000 + هيكل 40,000، عمر 12 شهرًا)، إهلاك يناير
8,333.33، استبدال المحرك 15 فبراير بجديد 70,000: جزئي المحرك
2,678.57، مجمعه 7,678.57، خسارة تقاعده 52,321.43. بعد الاستبدال
1400=110,000 و1410=−3,333.33. العكس يعيد 1400=100,000
و1410=−11,011.90 والمكوّن القديم نشطًا، فيطابق السجل الدفتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, reverse_journal
from assets.models import Asset, AssetComponent, AssetReplacement
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    register_report,
    replace_component,
    resolve_asset_accounts,
    reverse_replacement,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests import gl_balance, make_company
from core.services import create_fiscal_year
from modules.services import activate_module
from partners.models import Supplier
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class ReplacementReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        activate_module(self.company, "purchasing")
        create_fiscal_year(self.company, 2027)
        seed_asset_categories(self.company)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500000"),
            transaction_date=datetime.date(2027, 1, 1),
            description="تمويل",
            created_by=self.user,
        )
        from assets.models import AssetCategory

        category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة",
            acquisition_date=datetime.date(2027, 1, 1),
            depreciation_start_date=datetime.date(2027, 1, 1),
            original_cost=Decimal("100000"),
            base_cost=Decimal("0"),
            useful_life_months=12,
            **resolve_asset_accounts(self.company, category),
        )
        self.eng = AssetComponent.objects.create(
            asset=self.asset, code="ENG", name_ar="محرك", original_cost=Decimal("60000"), useful_life_months=12
        )
        AssetComponent.objects.create(
            asset=self.asset, code="BDY", name_ar="هيكل", original_cost=Decimal("40000"), useful_life_months=12
        )
        acquire_asset_cash(self.asset, treasury_account_id=self.cash.id, user=self.user)
        run_monthly_depreciation(self.company, 2027, 1, user=self.user)
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد")

    def _replace(self, source="CASH", new_cost="70000", **kw):
        return replace_component(
            self.asset,
            self.eng,
            replacement_date=datetime.date(2027, 2, 15),
            new_code="ENG2",
            new_name="محرك جديد",
            new_cost=new_cost,
            new_life_months=12,
            purchase_source=source,
            treasury_account_id=self.cash.id if source == "CASH" else None,
            supplier=self.supplier if source == "SUPPLIER_INVOICE" else None,
            warranty=source == "WARRANTY",
            valuation_amount="70000" if source == "WARRANTY" else None,
            user=self.user,
            **kw,
        )

    def _assert_restored(self):
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("100000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-11011.90"))
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("100000"))
        totals = register_report(self.company)["totals"]
        self.assertEqual(Decimal(totals["cost"]), Decimal("100000"))
        self.assertEqual(Decimal(totals["accumulated"]), Decimal("11011.90"))
        self.assertEqual(Decimal(totals["net_book_value"]), Decimal("88988.10"))
        self.eng.refresh_from_db()
        self.assertEqual(self.eng.status, AssetComponent.Status.ACTIVE)
        self.assertIsNone(self.eng.disposed_at)

    def test_reverse_cash_replacement_restores_everything(self):
        replacement = self._replace()
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-3333.33"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("330000"))

        reversed_rep = reverse_replacement(replacement, user=self.user)

        self._assert_restored()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("400000"))
        new = AssetComponent.objects.get(asset=self.asset, code="ENG2")
        self.assertEqual(new.status, AssetComponent.Status.DISPOSED)
        # الأصل وقيوده باقون للتدقيق وقيود العكس مربوطة.
        self.assertEqual(reversed_rep.status, AssetReplacement.Status.REVERSED)
        self.assertIsNotNone(reversed_rep.purchase_reversal_journal_id)
        self.assertIsNotNone(reversed_rep.retirement_reversal_journal_id)
        self.assertEqual(reversed_rep.purchase_journal.status, "REVERSED")
        self.assertEqual(reversed_rep.retirement_journal.status, "REVERSED")
        with self.assertRaises(ValueError):
            reverse_replacement(replacement, user=self.user)

    def test_reverse_supplier_invoice_replacement(self):
        replacement = self._replace(source="SUPPLIER_INVOICE")
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-70000"))
        reverse_replacement(replacement, user=self.user)
        self._assert_restored()
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0"))
        replacement.supplier_invoice.refresh_from_db()
        self.assertEqual(replacement.supplier_invoice.status, "REVERSED")

    def test_direct_invoice_reversal_blocked_then_replacement_reversal_restores(self):
        # فاتورة الاستبدال 45,000: عكسها مباشرة كان يعكس قيد الشراء
        # وحده ويترك الجديد نشطًا والقديم مستبدَلًا والسجل قائمًا.
        from purchasing.services import reverse_purchase_invoice

        replacement = self._replace(source="SUPPLIER_INVOICE", new_cost="45000")
        invoice = replacement.supplier_invoice
        self.assertEqual(invoice.total, Decimal("45000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("85000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-3333.33"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-45000"))

        with self.assertRaises(ValueError) as ctx:
            reverse_purchase_invoice(invoice, user=self.user)
        self.assertIn("مسارها المخصص", str(ctx.exception))

        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/purchasing/invoices/{invoice.id}/reverse/?company={self.company.id}")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسارها المخصص", resp.data["detail"])

        # لا شيء تغيّر: الفاتورة وقيدها والاستبدال والمكوّنان والدفتر.
        invoice.refresh_from_db()
        replacement.refresh_from_db()
        self.eng.refresh_from_db()
        new = AssetComponent.objects.get(asset=self.asset, code="ENG2")
        self.assertEqual(invoice.status, "POSTED")
        self.assertEqual(invoice.journal_entry.status, "POSTED")
        self.assertEqual(replacement.status, AssetReplacement.Status.POSTED)
        self.assertEqual(self.eng.status, AssetComponent.Status.REPLACED)
        self.assertEqual(new.status, AssetComponent.Status.ACTIVE)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("85000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-3333.33"))
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("-45000"))

        # المسار المخصص: القديم يعود، الجديد يُلغى، والسجل يطابق الدفتر.
        reverse_replacement(replacement, user=self.user)
        self._assert_restored()
        new.refresh_from_db()
        invoice.refresh_from_db()
        replacement.refresh_from_db()
        self.assertEqual(new.status, AssetComponent.Status.DISPOSED)
        self.assertEqual(invoice.status, "REVERSED")
        self.assertEqual(replacement.status, AssetReplacement.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0"))

    def test_reverse_warranty_replacement(self):
        before = gl_balance(self.company, "4200")
        replacement = self._replace(source="WARRANTY")
        self.assertEqual(gl_balance(self.company, "4200"), before - Decimal("70000"))
        reverse_replacement(replacement, user=self.user)
        self._assert_restored()
        self.assertEqual(gl_balance(self.company, "4200"), before)

    def test_reverse_refused_after_new_component_depreciation(self):
        replacement = self._replace()
        run_monthly_depreciation(self.company, 2027, 2, user=self.user)
        with self.assertRaises(ValueError):
            reverse_replacement(replacement, user=self.user)
        replacement.refresh_from_db()
        self.assertEqual(replacement.status, AssetReplacement.Status.POSTED)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))

    def test_direct_journal_reversal_of_either_leg_blocked(self):
        # عكس قيد الشراء أو التقاعد منفردًا من اليومية كان يحرّك
        # 1400 دون مزامنة السجل: الجديد يبقى ACTIVE والقديم REPLACED.
        replacement = self._replace()
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))
        for journal in (replacement.purchase_journal, replacement.retirement_journal):
            with self.assertRaises(ValueError) as ctx:
                reverse_journal(journal, created_by=self.user)
            self.assertIn("مسارها المخصص", str(ctx.exception))
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            f"/api/accounting/journals/{replacement.purchase_journal_id}/reverse/?company={self.company.id}"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسارها المخصص", resp.data["detail"])
        # لا شيء تغيّر: القيود والسجل والمكوّنان والدفتر.
        replacement.refresh_from_db()
        self.eng.refresh_from_db()
        new = AssetComponent.objects.get(asset=self.asset, code="ENG2")
        self.assertEqual(replacement.purchase_journal.status, "POSTED")
        self.assertEqual(replacement.retirement_journal.status, "POSTED")
        self.assertEqual(replacement.status, AssetReplacement.Status.POSTED)
        self.assertEqual(self.eng.status, AssetComponent.Status.REPLACED)
        self.assertEqual(new.status, AssetComponent.Status.ACTIVE)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("110000"))
        # المسار المخصص ما زال يعكس الكل ويطابق السجل الدفتر.
        reverse_replacement(replacement, user=self.user)
        self._assert_restored()
        # وعكس قيد العكس منفردًا مرفوض أيضًا فلا تعود رجل وحدها.
        replacement.refresh_from_db()
        with self.assertRaises(ValueError):
            reverse_journal(replacement.purchase_reversal_journal, created_by=self.user)
        self._assert_restored()

    def test_reverse_via_api(self):
        replacement = self._replace()
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/assets/replacements/{replacement.id}/reverse/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self._assert_restored()
