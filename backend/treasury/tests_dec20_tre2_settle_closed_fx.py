"""TRE-2 (٢): تسوية مستقلة تقفل بقية مركز أجنبي أُغلق.

إعادة التقييم تقفل `book_value` عند صفر عملة، لكن الجزء الذي في الأستاذ
ولا يحمل مبلغًا أجنبيًا (`unrevalued_base`) يبقى معلّقًا أبدًا.
`settle_closed_fx_position` تقفله على فروق العملة المحققة بسبب مكتوب،
ولا تُنادى تلقائيًا من إعادة التقييم.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import Currency
from core.services import create_company_with_setup
from core.testing import unique_company_name

from currency.models import ExchangeRate

from .models import TreasuryAccount
from .services import settle_closed_fx_position, unrealized_fx_summary


class SettleClosedFxBase:
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", symbol="$")
        self.today = datetime.date.today()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("50"))
        self.ledger = ChartOfAccount.objects.create(
            company=self.company, code="1901", name_ar="خزينة دولار", kind=ChartOfAccount.Kind.ASSET
        )
        self.expense = ChartOfAccount.objects.create(
            company=self.company, code="5901", name_ar="مصروف بنكي", kind=ChartOfAccount.Kind.EXPENSE
        )
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=self.ledger,
            currency=self.usd,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )

        settings, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings.realized_fx_gain_account = get_account(self.company, "4710")
        settings.realized_fx_loss_account = get_account(self.company, "5710")
        settings.save()

    def _base_movement(self, amount):
        """حركة بالعملة الأساسية على الحساب الأجنبي: تُحرّك الأستاذ ولا تحمل
        مبلغًا أجنبيًا، فيبقى الفرق في `unrevalued_base` بلا تقييم."""
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="مصروف بنكي بالعملة الأساسية",
            lines=[
                {"account": self.ledger, "debit": amount, "credit": Decimal("0")},
                {"account": self.expense, "debit": Decimal("0"), "credit": amount},
            ],
        )
        # الرصيد التشغيلي يتبع الدليل كما في المسار الحقيقي.
        self.account.current_balance += amount
        self.account.save(update_fields=["current_balance"])

    def _row(self):
        summary = unrealized_fx_summary(self.company, self.today)
        return next(row for row in summary["rows"] if row["treasury_account_id"] == self.account.pk)

    def test_closed_position_residual_is_settled(self):
        self._base_movement(Decimal("50"))
        row = self._row()
        self.assertEqual(row["fc_balance"], "0")
        self.assertEqual(row["unrevalued_base"], "50.00")
        self.assertTrue(row["needs_settlement"])

        result = settle_closed_fx_position(
            self.company, self.account, reason="إغلاق مركز الدولار — مصروف بنكي بلا مبلغ أجنبي", as_of=self.today
        )
        self.assertTrue(result["posted"])
        self.assertEqual(result["unrevalued_base"], "50.00")
        entry = JournalEntry.objects.get(pk=result["journal_entry_id"])
        self.assertEqual(entry.source_type, "fx_settlement")
        self.assertIn("إغلاق مركز الدولار", entry.description)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("0"))
        # بعد التسوية لا بقية: الصف يسقط من الملخص (لا أجنبي ولا دفترية ولا
        # جزء غير مُعاد تقييمه) أو يبقى بلا علم، والتشغيل الثاني يرفض.
        remaining = [
            row
            for row in unrealized_fx_summary(self.company, self.today)["rows"]
            if row["treasury_account_id"] == self.account.pk
        ]
        self.assertTrue(all(not row["needs_settlement"] for row in remaining))
        with self.assertRaises(ValueError):
            settle_closed_fx_position(self.company, self.account, reason="تشغيل ثانٍ", as_of=self.today)

    def test_open_position_is_refused(self):
        self.account.opening_amount_fc = Decimal("100")
        self.account.opening_rate = Decimal("10")
        self.account.save(update_fields=["opening_amount_fc", "opening_rate"])
        with self.assertRaises(ValueError) as caught:
            settle_closed_fx_position(self.company, self.account, reason="محاولة على مركز مفتوح", as_of=self.today)
        self.assertIn("لم يُغلق", str(caught.exception))

    def test_reason_is_required(self):
        self._base_movement(Decimal("50"))
        with self.assertRaises(ValueError) as caught:
            settle_closed_fx_position(self.company, self.account, reason="   ", as_of=self.today)
        self.assertIn("سبب التسوية مطلوب", str(caught.exception))

    def test_preview_posts_nothing(self):
        self._base_movement(Decimal("50"))
        result = settle_closed_fx_position(self.company, self.account, reason="معاينة", as_of=self.today, dry_run=True)
        self.assertFalse(result["posted"])
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="fx_settlement").exists())


class SettleClosedFxPositionTests(SettleClosedFxBase, TestCase):
    """تستات الخدمة — الاسم محفوظ كما هو."""


class SettleClosedFxApiTests(SettleClosedFxBase, TestCase):
    """الزر: `POST /api/treasury/accounts/{id}/settle-closed-fx/`."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username="fx-settle-admin", password="x", is_superuser=True, company=self.company
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = f"/api/treasury/accounts/{self.account.pk}/settle-closed-fx/"

    def test_button_preview_then_settle(self):
        self._base_movement(Decimal("50"))
        preview = self.client.post(self.url, {"reason": "معاينة قبل الترحيل", "preview": True}, format="json")
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertFalse(preview.data["posted"])
        posted = self.client.post(self.url, {"reason": "إغلاق مركز الدولار"}, format="json")
        self.assertEqual(posted.status_code, 201, posted.content)
        self.assertTrue(posted.data["posted"])

    def test_button_requires_reason(self):
        self._base_movement(Decimal("50"))
        res = self.client.post(self.url, {"reason": "  "}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
