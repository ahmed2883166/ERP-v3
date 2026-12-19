"""TRE-4 — مطابقة البنك الأجنبي لا تُقفل بقيود معروفة المصدر.

قيود الافتتاحي وإعادة التقييم وقيود الخزائن الشقيقة كانت تُعرض «قيودًا
يدوية بعملة الشركة» فتمنع إكمال مطابقة البنك الأجنبي بلا أي إدخال يدوي
حقيقي. القيد اليدوي الحقيقي يبقى مانعًا.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from core.services import get_or_create_currency
from treasury.services import post_treasury_opening

from .services import compute_summary, create_reconciliation
from .tests_fixes_dec14_foreign_currency import ForeignCurrencyReconciliationTests  # noqa: F401  (بنية مشتركة)


class ForeignReconKnownSourceEntriesTests(ForeignCurrencyReconciliationTests):
    def _foreign_account(self):
        account = self._account(get_or_create_currency("USD"))
        post_treasury_opening(account, entry_date=datetime.date(2025, 12, 31))
        return account

    def _recon(self, account, balance="0"):
        return create_reconciliation(
            company=self.company,
            treasury_account=account,
            year=2026,
            month=1,
            statement_balance=Decimal(balance),
            created_by=self.user,
        )

    def test_opening_and_revaluation_are_not_manual_entries(self):
        account = self._foreign_account()
        for source_type in ("fx_revaluation", "treasury_opening"):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 1, 5),
                description=f"قيد {source_type}",
                lines=[
                    {"account": account.account, "debit": Decimal("500"), "credit": Decimal("0")},
                    {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("500")},
                ],
                source_type=source_type,
                source_id=str(account.pk),
                created_by=self.user,
            )
        summary = compute_summary(self._recon(account))
        kinds = [b["kind"] for b in summary["blockers"]]
        self.assertNotIn("foreign_manual_entries", kinds)

    def test_real_manual_entry_still_blocks(self):
        account = self._foreign_account()
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 5),
            description="قيد يدوي",
            lines=[
                {"account": account.account, "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("700")},
            ],
            source_type="manual",
            created_by=self.user,
        )
        summary = compute_summary(self._recon(account))
        kinds = [b["kind"] for b in summary["blockers"]]
        self.assertIn("foreign_manual_entries", kinds)
