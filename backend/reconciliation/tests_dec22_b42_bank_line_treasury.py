"""بند ٦ (تقرير ٦ سنوات): رسوم/فائدة بنكية من بند كشف بلا حركة خزينة.

قبل الإصلاح: `create_bank_fee_from_line` و`create_bank_income_from_line`
كانا يرحّلان القيد مباشرة على حساب البنك بلا حركة خزينة، فينقص الرصيد
الدفتري (1010) وحده ويبقى الرصيد التشغيلي على حاله — فيظهر فرق دائم في
مطابقة الخزينة بقدر كل رسوم/فائدة (التقرير: تشغيلي 456,950 مقابل دليل
457,175 نهاية 2025، و1010 = −225 دائمًا).

الاختبار يفشل على الشفرة القديمة (لا حركة خزينة، والفرق = مبلغ البند)
وينجح بعد الترحيل عبر `post_treasury_transaction`.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import treasury_reconciliation

from .models import BankReconciliation
from .services import add_statement_line, create_bank_fee_from_line, create_bank_income_from_line


class BankLineTreasuryMovementTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )

    def _recon(self, month=3, balance="100000"):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=month,
            statement_balance=Decimal(balance),
        )

    def _treasury_row(self):
        rows = [row for row in treasury_reconciliation(self.company) if row["gl_account_code"] == "1010"]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_fee_line_creates_treasury_payment_and_reconciles(self):
        recon = self._recon()
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 10), description="رسوم كشف", amount=Decimal("-275")
        )

        entry = create_bank_fee_from_line(recon=recon, line=line)

        txn = TreasuryTransaction.objects.get(company=self.company, journal_entry=entry)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(txn.amount, Decimal("275.00"))
        self.assertEqual(txn.treasury_account_id, self.bank.pk)
        self.assertEqual(entry.source_type, "bank_fee")
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("99725.00"), "الرصيد التشغيلي يتحرك مع القيد")
        row = self._treasury_row()
        self.assertEqual(
            Decimal(row["difference"]), Decimal("0.00"), f"تشغيلي={row['current_balance']} دليل={row['gl_balance']}"
        )
        self.assertTrue(row["reconciled"])

    def test_income_line_creates_treasury_receipt_and_reconciles(self):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.bank_income_account = get_account(self.company, "4200")
        settings_row.save(update_fields=["bank_income_account"])
        recon = self._recon(balance="100500")
        line = add_statement_line(
            recon=recon, line_date=datetime.date(2026, 3, 12), description="فائدة بنكية", amount=Decimal("500")
        )

        entry = create_bank_income_from_line(recon=recon, line=line)

        txn = TreasuryTransaction.objects.get(company=self.company, journal_entry=entry)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.RECEIPT)
        self.assertEqual(txn.amount, Decimal("500.00"))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("100500.00"))
        row = self._treasury_row()
        self.assertEqual(
            Decimal(row["difference"]), Decimal("0.00"), f"تشغيلي={row['current_balance']} دليل={row['gl_balance']}"
        )
        self.assertTrue(row["reconciled"])
