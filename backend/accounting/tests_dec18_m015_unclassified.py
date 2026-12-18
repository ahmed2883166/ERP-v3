"""M-015: القبض غير المصنّف التزام على 2190 لا أصل سالب على 1990."""

from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import effective_journal_lines, get_account
from retail.tests import make_company
from treasury.models import TreasuryAccount


def _balance(company, code):
    total = Decimal("0")
    for line in effective_journal_lines(company).filter(account__code=code):
        total += line.debit - line.credit
    return total


def _legacy_credit_on_1990(company, admin, amount="20000"):
    """قيد قديم يدين 1990 (قبل الإصلاح) — يُنشأ مباشرة بلا post_journal."""
    entry = JournalEntry.objects.create(
        company=company,
        entry_date="2026-01-01",
        description="قبض غير مصنّف قديم",
        status=JournalEntry.Status.POSTED,
        # الاستلامات القديمة كانت حركات خزينة لا قيود افتتاح.
        source_type="treasury_transaction",
        created_by=admin,
    )
    JournalLine.objects.create(
        entry=entry, account=get_account(company, "1000"), debit=Decimal(amount), credit=Decimal("0")
    )
    JournalLine.objects.create(
        entry=entry, account=get_account(company, "1990"), debit=Decimal("0"), credit=Decimal(amount)
    )
    return entry


class UnclassifiedReceiptAccountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()

    def test_account_2190_is_a_liability(self):
        account = get_account(self.company, "2190")
        self.assertEqual(account.kind, ChartOfAccount.Kind.LIABILITY)
        self.assertEqual(account.name_ar, "قبض غير مصنّف")

    def test_receipt_creates_2190_on_a_company_chart_without_it(self):
        """شركة قائمة دليلها بلا 2190: القبض ينشئ الحساب ويرحّل بدل 500."""
        ChartOfAccount.objects.filter(company=self.company, code="2190").delete()
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="2190").exists())
        bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=bank,
            kind="RECEIPT",
            amount=Decimal("1500"),
            transaction_date="2026-03-05",
            description="قبض بلا تصنيف",
            created_by=self.admin,
        )
        self.assertTrue(ChartOfAccount.objects.filter(company=self.company, code="2190").exists())
        self.assertEqual(_balance(self.company, "2190"), Decimal("-1500"))
        self.assertEqual(_balance(self.company, "1990"), Decimal("0"))

    def test_reclassify_command_moves_legacy_credit_to_2190(self):
        """رصيد دائن قديم على 1990 يُنقل إلى 2190 بأمر --apply، والمعاينة لا تكتب."""
        _legacy_credit_on_1990(self.company, self.admin)
        self.assertEqual(_balance(self.company, "1990"), Decimal("-20000"))

        call_command("reclassify_1990_credit", stdout=open("/dev/null", "w"))
        self.assertEqual(_balance(self.company, "1990"), Decimal("-20000"))

        call_command("reclassify_1990_credit", "--apply", "--date", "2026-03-10", stdout=open("/dev/null", "w"))
        self.assertEqual(_balance(self.company, "1990"), Decimal("0"))
        self.assertEqual(_balance(self.company, "2190"), Decimal("-20000"))
        self.assertEqual(_balance(self.company, "1000"), Decimal("20000"))

    def test_opening_entry_type_does_not_open_a_credit_on_1990(self):
        """لا استثناء افتتاحي: نوع source_type وحده لا يسمح بدائن على 1990."""
        from accounting.services import post_journal

        with self.assertRaisesMessage(ValueError, "2190"):
            post_journal(
                company=self.company,
                entry_date="2026-01-01",
                description="محاولة قبض غير مصنّف",
                lines=[
                    {"account": get_account(self.company, "1000"), "debit": Decimal("700"), "credit": Decimal("0")},
                    {"account": get_account(self.company, "1990"), "debit": Decimal("0"), "credit": Decimal("700")},
                ],
                source_type="opening_entry",
                created_by=self.admin,
            )

    def test_foreign_credit_fc_on_1990_is_refused_too(self):
        """الثقب الآخر: سطر بعملة أجنبية يحمل الدائن في credit_fc وحده."""
        from accounting.services import post_journal
        from core.models import Currency

        usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        with self.assertRaisesMessage(ValueError, "2190"):
            post_journal(
                company=self.company,
                entry_date="2026-01-01",
                description="قبض أجنبي غير مصنّف",
                lines=[
                    {"account": get_account(self.company, "1000"), "debit": Decimal("5000"), "credit": Decimal("0")},
                    {"account": get_account(self.company, "1990"), "debit": Decimal("0"), "credit_fc": Decimal("100")},
                ],
                currency=usd,
                exchange_rate="50",
                created_by=self.admin,
            )
