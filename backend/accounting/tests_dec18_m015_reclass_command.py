from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, post_journal, seed_default_chart
from core.services import create_company_with_setup


class ReclassifyCommandTests(TestCase):
    def _balance(self, company, code):
        return sum(
            (ln.debit - ln.credit for ln in effective_journal_lines(company).filter(account__code=code)),
            Decimal("0"),
        )

    def test_dry_run_does_not_write_and_apply_moves_the_balance(self):
        c = create_company_with_setup(name="شركة إعادة تصنيف", currency_code="EGP", country="EG")
        seed_default_chart(c)
        post_journal(
            company=c,
            entry_date="2026-12-01",
            description="قبض غير مصنّف تاريخي",
            lines=[
                {"account": get_account(c, "1000"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(c, "1990"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        self.assertEqual(self._balance(c, "1990"), Decimal("-500"))
        call_command("reclassify_unclassified_receipts", company=c.pk, date="2026-12-31")
        self.assertEqual(self._balance(c, "1990"), Decimal("-500"), "dry-run كتب قيدًا!")
        call_command("reclassify_unclassified_receipts", company=c.pk, date="2026-12-31", apply=True)
        self.assertEqual(self._balance(c, "1990"), Decimal("0"))
        self.assertEqual(self._balance(c, "2190"), Decimal("-500"))
